"""The newest days, straight from NASA, for the stretch the mirror does not have yet.

Two routes, both near-real-time (provisional) data:

  with a FIRMS key   the area API, asked for one 5-degree tile at a time (small and quick)
  without a key      NASA's world files of the last 7 days (about 55 MB for all satellites,
                     downloaded once and shared by every tile, refreshed every 3 hours)

    fetch(tile, dest, since)   write the tile's detections from `since` to now
    world("24h" | "7d")        path of the cached world file, downloaded when stale

`since` is how far the mirror reaches. Without a key, days between that and the start of
the 7-day file cannot be fetched; the tile's footer records where its data begins
(`covers_from`) so the page can mark the hole as "no data" instead of drawing zero.

The key is never written to disk or put in an error message.
"""
from __future__ import annotations

import datetime as dt
import io
from pathlib import Path

import pandas as pd
import requests

from .. import config, store
from ..regions import tile_bounds

WORLD_URL = "https://firms.modaps.eosdis.nasa.gov/data/active_fire/{folder}/csv/{name}_Global_{span}.csv"
WORLD_FILES = {"N20": ("noaa-20-viirs-c2", "J1_VIIRS_C2"), "N21": ("noaa-21-viirs-c2", "J2_VIIRS_C2"),
               "MODIS": ("modis-c6.1", "MODIS_C6_1")}
WORLD_MAX_AGE = {"24h": dt.timedelta(hours=1), "7d": dt.timedelta(hours=3)}
API_URL = "https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{source}/{w},{s},{e},{n}/{days}/{start}"
API_SOURCES = {"N20": "VIIRS_NOAA20_NRT", "N21": "VIIRS_NOAA21_NRT", "MODIS": "MODIS_NRT"}
API_DAYS = 5                  # the most one request may ask for
MAX_BACK_DAYS = 30            # never reach further back than this, however stale the mirror
MODIS_SAT = {"T": "Terra", "Terra": "Terra", "A": "Aqua", "Aqua": "Aqua"}
SECONDS_WORLD = 45            # measured on a home connection: the 7-day files
SECONDS_TILE_API = 4
AGENT = {"User-Agent": "hotspot-explorer"}


class RecentError(RuntimeError):
    pass


class Stopped(RecentError):
    pass


def to_raw(d: pd.DataFrame, sat: str | None = None) -> pd.DataFrame:
    """A FIRMS CSV (world file or API; VIIRS or MODIS layout) in the store's columns.
    `sat` names the satellite for VIIRS files; MODIS files say Terra or Aqua per row."""
    if "latitude" not in d.columns or "acq_date" not in d.columns:
        raise RecentError("NASA's file does not have the expected columns.")
    modis = "brightness" in d.columns
    out = pd.DataFrame({"lat": d["latitude"].astype("float64"), "lon": d["longitude"].astype("float64")})
    out["acq_time"] = pd.to_datetime(d["acq_date"].astype(str) + " " + d["acq_time"].astype(str).str.zfill(4),
                                     format="%Y-%m-%d %H%M").astype("datetime64[us]")
    out["satellite"] = d["satellite"].astype(str).map(MODIS_SAT) if modis else sat
    out["night"] = (d["daynight"] == "N").to_numpy()
    out["frp"] = pd.to_numeric(d["frp"], errors="coerce").astype("float32")
    if modis:
        pct = pd.to_numeric(d["confidence"], errors="coerce")
        out["conf"] = "n"
        out.loc[(pct < 30).to_numpy(), "conf"] = "l"
        out.loc[(pct >= 80).to_numpy(), "conf"] = "h"
    else:                                   # "low"/"nominal"/"high" in the files, l/n/h from the API
        conf = d["confidence"].astype(str).str[:1].str.lower()
        out["conf"] = conf.where(conf.isin(["l", "n", "h"]), "n").to_numpy()
    out["type"] = -1
    out["processing"] = "NRT"
    out["ti4"] = pd.to_numeric(d["brightness" if modis else "bright_ti4"], errors="coerce").astype("float32")
    out["ti5"] = pd.to_numeric(d["bright_t31" if modis else "bright_ti5"], errors="coerce").astype("float32")
    out["scan"] = pd.to_numeric(d["scan"], errors="coerce").astype("float32")
    out["track"] = pd.to_numeric(d["track"], errors="coerce").astype("float32")
    return out[out["satellite"].notna()].reset_index(drop=True)


def _download(url: str, stop=None, hide: str | None = None) -> pd.DataFrame:
    """One CSV from NASA. `stop` is asked between chunks; `hide` is removed from errors."""
    try:
        with requests.get(url, stream=True, timeout=(15, 120), headers=AGENT) as r:
            chunks = []
            for c in r.iter_content(1 << 16):
                if stop is not None and stop():
                    raise Stopped("Stopped.")
                chunks.append(c)
            text = b"".join(chunks).decode("utf-8", "replace")
            if r.status_code != 200 or not text.startswith("latitude"):
                raise RecentError(f"NASA answered {r.status_code}: {text[:120].strip()}")
    except requests.RequestException as e:
        raise RecentError(f"Could not reach NASA: {type(e).__name__}") from None
    except RecentError as e:
        if hide:
            raise type(e)(str(e).replace(hide, "KEY")) from None
        raise
    return pd.read_csv(io.StringIO(text), dtype={"acq_time": str, "satellite": str, "confidence": str})


def world_path(span: str) -> Path:
    return config.data_dir() / "recent" / f"world_{span}.parquet"


def world_is_fresh(span: str, now: dt.datetime | None = None) -> bool:
    p = world_path(span)
    if not p.is_file():
        return False
    try:
        fetched = dt.datetime.fromisoformat(store.read_meta(p)["fetched"])
    except Exception:
        return False
    return (now or dt.datetime.now(dt.timezone.utc)) - fetched < WORLD_MAX_AGE[span]


def world(span: str = "24h", stop=None) -> Path:
    """NASA's keyless world file of the last 24 hours or 7 days, all running satellites,
    cached in the data folder and downloaded again when stale."""
    p = world_path(span)
    if world_is_fresh(span):
        return p
    frames = []
    for sat, (folder, name) in WORLD_FILES.items():
        csv = _download(WORLD_URL.format(folder=folder, name=name, span=span), stop)
        frames.append(to_raw(csv, None if sat == "MODIS" else sat))
    df = pd.concat(frames, ignore_index=True)
    store.write_tile(df, p, source="nasa_world", span=span)
    return p


def _cut(df: pd.DataFrame, bounds) -> pd.DataFrame:
    w, s, e, n = bounds                     # same half-open edges as the mirror tiles
    return df[(df["lat"] >= s) & (df["lat"] < n) & (df["lon"] >= w) & (df["lon"] < e)]


def _api(key: str, bounds, first: dt.date, last: dt.date, stop=None) -> pd.DataFrame:
    w, s, e, n = bounds
    frames = []
    for sat, source in API_SOURCES.items():
        day = first
        while day <= last:
            days = min(API_DAYS, (last - day).days + 1)
            url = API_URL.format(key=key, source=source, w=w, s=s, e=e, n=n, days=days, start=day.isoformat())
            frames.append(to_raw(_download(url, stop, hide=key), None if sat == "MODIS" else sat))
            day += dt.timedelta(days=days)
    return pd.concat(frames, ignore_index=True)


def fetch(tile: str, dest: Path, since: pd.Timestamp, stop=None, now: dt.datetime | None = None) -> int:
    """Write the tile's detections from the day of `since` up to now into `dest`."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.date()
    first = max(pd.Timestamp(since).date(), today - dt.timedelta(days=MAX_BACK_DAYS))
    bounds = tile_bounds(tile)
    key = config.map_key()
    df = route = None
    note = ""
    if key:
        try:
            df, route, covers_from = _api(key, bounds, first, today, stop), "api", first
        except Stopped:
            raise
        except RecentError as e:            # a bad key or a busy service: use the world files
            note = str(e)
    if df is None:
        w = pd.read_parquet(world("7d", stop))
        route = "world"
        # the file normally starts at midnight UTC (seen: 00:00); if it ever starts part-way
        # through a day, count from the first whole one
        start = w["acq_time"].min() if len(w) else pd.Timestamp(today)
        whole = start.normalize() + pd.Timedelta(days=0 if start.hour < 2 else 1)
        covers_from = max(first, whole.date())
        df = w
    df = _cut(df, bounds)
    df = df[df["acq_time"] >= pd.Timestamp(covers_from)]
    df = df.drop_duplicates(["satellite", "acq_time", "lat", "lon"])
    return store.write_tile(df, dest, source="recent", route=route, covers_from=covers_from.isoformat(),
                            covers_to=now.isoformat(timespec="seconds"), note=note[:200])
