"""The local store: downloaded detections as plain parquet files, and the one query on top.

Layout (under the data folder):

    tiles/mirror/<year>/<tile>.parquet     one fixed 5-degree tile for one calendar year
    tiles/recent/<year>/<tile>.parquet     the same tile's newest days, straight from NASA
                                           (the stretch the mirror does not have yet)

A file that exists is held, including an empty one ("looked, nothing there"), so the folder
itself is the record of what has been downloaded. Files are written to `.part` and renamed.
Each file's footer says when it was fetched, how many near-real-time rows it holds and the
schema version.

    detections(area, start, end, satellites=VIIRS, min_conf="l") -> DataFrame

One row per detection:
  lat, lon
  acq_time     UTC
  solar_time   local solar time at the detection (UTC + longitude / 15 h)
  day          calendar day of solar_time, so one night pass is never split in two
  satellite    SNPP | N20 | N21 | Terra | Aqua
  night        True for night passes
  frp          fire radiative power, MW
  conf         l | n | h   (MODIS percentages: under 30 = l, 30-79 = n, 80+ = h)
  type         0 vegetation, 1 volcano, 2 static land source, 3 offshore; -1 unknown (NRT)
  processing   SP (final) | NRT (near real time, provisional)
  ti4, ti5     brightness temperatures, K;  scan, track  pixel size, km

Final data wins: where a satellite has final rows up to some day, its provisional rows up
to that day are dropped. A detection held by both the mirror and the newest-days file is
returned once.

    coverage(area) -> how far the held data reaches, and any hole before the newest days
    example(...)   -> the same query on the small example bundled with the package
"""
from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import config
from .regions import Area, tile_bounds

VIIRS = ("SNPP", "N20", "N21")
MODIS = ("Terra", "Aqua")
SATELLITES = VIIRS + MODIS
SCHEMA_VERSION = 1
FIRST_YEAR = 2000

RAW = pa.schema([
    ("lat", pa.float64()), ("lon", pa.float64()), ("acq_time", pa.timestamp("us")),
    ("satellite", pa.string()), ("night", pa.bool_()), ("frp", pa.float32()),
    ("conf", pa.string()), ("type", pa.int8()), ("processing", pa.string()),
    ("ti4", pa.float32()), ("ti5", pa.float32()), ("scan", pa.float32()), ("track", pa.float32()),
])
RAW_COLUMNS = RAW.names
COLUMNS = ["lat", "lon", "acq_time", "solar_time", "day", "satellite", "night", "frp", "conf",
           "type", "processing", "ti4", "ti5", "scan", "track"]
_CONF = {"l": ("l", "n", "h"), "n": ("n", "h"), "h": ("h",)}

REFRESH_CURRENT_HOURS = 12      # this year's tiles are fetched again when older than this
REFRESH_NRT_DAYS = 30           # older tiles that still hold provisional rows
REFRESH_RECENT_HOURS = 3        # the newest days
RECENT_DAYS = 45                # a range ending within this many days of today needs them


def tile_path(source: str, year: int, tile: str) -> Path:
    return config.data_dir() / "tiles" / source / str(year) / f"{tile}.parquet"


def write_tile(df: pd.DataFrame, path: Path, **meta) -> int:
    """Write one tile atomically. `df` must have RAW_COLUMNS; extra columns are dropped."""
    missing = [c for c in RAW_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"tile is missing columns: {missing}")
    table = pa.Table.from_pandas(df[RAW_COLUMNS], schema=RAW, preserve_index=False)
    info = {"schema_version": str(SCHEMA_VERSION),
            "fetched": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "nrt_rows": str(int((df["processing"] == "NRT").sum())),
            **{k: str(v) for k, v in meta.items()}}
    table = table.replace_schema_metadata({f"hotspots.{k}": v for k, v in info.items()})
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    pq.write_table(table, part, compression="zstd")
    os.replace(part, path)
    return table.num_rows


def read_meta(path: Path) -> dict:
    md = pq.read_schema(path).metadata or {}
    return {k.decode()[9:]: v.decode() for k, v in md.items() if k.startswith(b"hotspots.")}


def is_stale(path: Path, year: int, now: dt.datetime | None = None, source: str = "mirror") -> bool:
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        meta = read_meta(path)
        age = now - dt.datetime.fromisoformat(meta["fetched"])
    except Exception:
        return True                      # unreadable footer: fetch it again
    if int(meta.get("schema_version", 0)) != SCHEMA_VERSION:
        return True
    if source == "recent":
        return age > dt.timedelta(hours=REFRESH_RECENT_HOURS)
    if year >= now.year:
        return age > dt.timedelta(hours=REFRESH_CURRENT_HOURS)
    return int(meta.get("nrt_rows", 0)) > 0 and age > dt.timedelta(days=REFRESH_NRT_DAYS)


@dataclass(frozen=True)
class Unit:
    """One piece of the store an area needs: a tile-year from the mirror, a tile's newest
    days (source "recent"), or a year the local archive already covers (source "local",
    nothing to fetch)."""
    source: str
    year: int
    tile: str
    held: bool
    stale: bool = False

    @property
    def needed(self) -> bool:
        return not self.held or self.stale


def _years(start: pd.Timestamp, end: pd.Timestamp) -> range:
    # one day either side: the local day at the area's longitude is not the UTC day
    a, b = (start - pd.Timedelta(days=1)).year, (end + pd.Timedelta(days=1)).year
    return range(max(FIRST_YEAR, a), b + 1)


def plan(area: Area, start, end, now: dt.datetime | None = None) -> list[Unit]:
    """What `area` needs for these dates, and which parts are already on disk."""
    from .sources import local_archive
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    now = now or dt.datetime.now(dt.timezone.utc)
    local_years = local_archive.years()
    units = []
    for year in _years(start, end):
        if year > now.year:
            continue
        if year in local_years:
            units.append(Unit("local", year, "", held=True))
            continue
        for tile in area.tiles():
            p = tile_path("mirror", year, tile)
            held = p.is_file()
            units.append(Unit("mirror", year, tile, held=held, stale=held and is_stale(p, year, now)))
    if end >= pd.Timestamp(now.date()) - pd.Timedelta(days=RECENT_DAYS):
        for tile in area.tiles():
            p = tile_path("recent", now.year, tile)
            held = p.is_file()
            units.append(Unit("recent", now.year, tile, held=held,
                              stale=held and is_stale(p, now.year, now, "recent")))
    return units


def _recent_paths(area: Area) -> list[Path]:
    root = config.data_dir() / "tiles" / "recent"
    return [p for t in area.tiles() for p in sorted(root.glob(f"*/{t}.parquet"))]


def coverage(area: Area, now: dt.datetime | None = None) -> dict:
    """How far the data held for `area` reaches: {"to": time or None, "gap": (first day,
    last day) or None}. `gap` is a run of days between the end of the mirror and the start
    of the newest-days files that nothing on disk covers. None means unknown."""
    now = now or dt.datetime.now(dt.timezone.utc)
    mirror_to, recent_from, recent_to = [], [], []
    for tile in area.tiles():
        for source, keys, outs in (("mirror", ("covered_to",), (mirror_to,)),
                                   ("recent", ("covers_from", "covers_to"), (recent_from, recent_to))):
            p = tile_path(source, now.year, tile)
            try:
                meta = read_meta(p) if p.is_file() else {}
            except Exception:
                meta = {}
            for k, out in zip(keys, outs):
                t = pd.Timestamp(meta[k]) if meta.get(k) else None
                out.append(None if t is None else t.tz_localize(None) if t.tzinfo is None else t.tz_convert(None))
    m = None if not mirror_to or None in mirror_to else min(mirror_to)
    if not recent_to or None in recent_to or None in recent_from:
        return {"to": m, "gap": None}
    gap = None
    if m is not None:
        a, b = m.normalize() + pd.Timedelta(days=1), max(recent_from).normalize() - pd.Timedelta(days=1)
        gap = (a, b) if a <= b else None
    return {"to": min(recent_to), "gap": gap}


def _in(values) -> str:
    return "(" + ",".join("'" + str(v).replace("'", "") + "'" for v in sorted(values)) + ")"


def _read_tiles(paths: list[Path], bounds, t0, t1, sats) -> pd.DataFrame:
    w, s, e, n = bounds
    con = duckdb.connect()
    try:
        return con.execute(
            f"SELECT {', '.join(RAW_COLUMNS)} FROM read_parquet(?) "
            f"WHERE lat BETWEEN {s} AND {n} AND lon BETWEEN {w} AND {e} "
            f"AND acq_time >= TIMESTAMP '{t0}' AND acq_time < TIMESTAMP '{t1}' "
            f"AND satellite IN {_in(sats)}", [[p.as_posix() for p in paths]]).df()
    finally:
        con.close()


def detections(area: Area, start, end, satellites=VIIRS, min_conf: str = "l") -> pd.DataFrame:
    """Every detection in `area` whose local day is within start..end, from what is on disk.
    Parts that were never downloaded are simply absent: see plan()."""
    from .sources import local_archive
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    sats = set(satellites) & set(SATELLITES)
    if not sats or end < start:
        return pd.DataFrame(columns=COLUMNS)
    t0, t1 = start - pd.Timedelta(days=1), end + pd.Timedelta(days=2)
    local_years = local_archive.years()
    parts, tiles = [], []
    for year in _years(start, end):
        if year in local_years:
            a, b = max(t0, pd.Timestamp(year, 1, 1)), min(t1, pd.Timestamp(year + 1, 1, 1))
            parts.append(local_archive.read(area.bounds, a, b, sats))
        else:
            tiles += [p for p in (tile_path("mirror", year, t) for t in area.tiles()) if p.is_file()]
    if tiles:
        parts.append(_read_tiles(tiles, area.bounds, t0, t1, sats))
    parts = [p for p in parts if len(p)]
    newest = _recent_paths(area)
    if newest:
        fresh = _read_tiles(newest, area.bounds, t0, t1, sats)
        if len(fresh):
            parts.append(_not_held(fresh, parts))
    if not parts:
        return pd.DataFrame(columns=COLUMNS)
    df = pd.concat(parts, ignore_index=True) if len(parts) > 1 else parts[0]
    return _finish(df, area, start, end, min_conf)


EXAMPLE = Path(__file__).parent / "data" / "example.parquet"


def example(area: Area, start, end, satellites=SATELLITES, min_conf: str = "l") -> pd.DataFrame:
    """detections() on the bundled example file instead of the data folder (no download)."""
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    df = pd.read_parquet(EXAMPLE)
    return _finish(df[df["satellite"].isin(set(satellites))], area, start, end, min_conf)


def _finish(df: pd.DataFrame, area: Area, start: pd.Timestamp, end: pd.Timestamp, min_conf: str) -> pd.DataFrame:
    df = df[df["conf"].isin(_CONF[min_conf])]
    df = df[area.contains(df["lon"].to_numpy(), df["lat"].to_numpy())]
    df = drop_superseded(df)
    df = with_local_day(df)
    df = df[(df["day"] >= start) & (df["day"] <= end)].reset_index(drop=True)
    return df[COLUMNS]


def with_local_day(df: pd.DataFrame) -> pd.DataFrame:
    """Sort by time and add solar_time and day (see the top of this file)."""
    df = df.sort_values("acq_time", kind="stable").reset_index(drop=True)
    df["acq_time"] = df["acq_time"].astype("datetime64[us]")
    df["solar_time"] = df["acq_time"] + pd.to_timedelta(np.round(df["lon"].to_numpy() * 240), unit="s")
    df["day"] = df["solar_time"].dt.normalize()
    return df


SAME_PASS = pd.Timedelta(minutes=2)


def _not_held(fresh: pd.DataFrame, parts: list[pd.DataFrame]) -> pd.DataFrame:
    """The newest-days rows that the other parts do not already hold. The same detection
    is the same satellite and pixel centre within two minutes: NASA's deliveries of one
    pass can differ by a minute in the time stamp (seen for NOAA-21)."""
    where = ["satellite", "_lat", "_lon"]

    def keyed(df):
        return df.assign(_lat=(df["lat"] * 1e4).round().astype("int64"), _lon=(df["lon"] * 1e4).round().astype("int64"))
    fresh = keyed(fresh)
    fresh = fresh[~fresh.duplicated(where + ["acq_time"])].reset_index(drop=True)
    t = fresh["acq_time"].min() - SAME_PASS
    old = [keyed(p[p["acq_time"] >= t])[where + ["acq_time"]] for p in parts]
    old = [p for p in old if len(p)]
    if old:
        m = fresh[where + ["acq_time"]].reset_index().merge(
            pd.concat(old, ignore_index=True).rename(columns={"acq_time": "_held"}), on=where)
        held = m.loc[(m["acq_time"] - m["_held"]).abs() <= SAME_PASS, "index"].unique()
        fresh = fresh.drop(index=held)
    return fresh.drop(columns=["_lat", "_lon"])


def drop_superseded(df: pd.DataFrame) -> pd.DataFrame:
    """Final data wins: drop a satellite's provisional rows up to its last final day."""
    nrt = (df["processing"] == "NRT").to_numpy()
    if not nrt.any() or nrt.all():
        return df
    date = df["acq_time"].dt.normalize()
    sp_last = date[~nrt].groupby(df["satellite"][~nrt]).max()
    cut = df["satellite"].map(sp_last)
    return df[~(nrt & (date <= cut).fillna(False).to_numpy())]
