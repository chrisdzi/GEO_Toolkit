"""An existing FIRMS parquet store on this computer, read in place.

Optional, and off unless settings.toml has a [local_archive] section (see config.py). It
is for people who already hold a bulk copy: complete years found there are never
downloaded again. Nothing is ever written to it.

Expected layout:
  archive/<Country>/<sensor>_<year>.parquet    yearly country files (land only)
  api/<SAT>/<year>/*.parquet                   world chunks from the FIRMS area API
  inventory.parquet                            one row per file: path, part (archive|api),
                                               date_min, date_max, lat_min/max, lon_min/max
Columns in the files: lat, lon, date, hhmm, sat, night, frp, conf, type, ti4, ti5, scan
(api files also: track, proc).

    years()                      complete calendar years it covers
    read(bounds, t0, t1, sats)   rows in the store's raw schema
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import duckdb
import pandas as pd

from .. import config, store

_BASE = ("lat, lon, date + to_minutes(CAST((hhmm // 100) * 60 + hhmm % 100 AS INTEGER)) AS acq_time, "
         "sat AS satellite, night, CAST(frp AS FLOAT) AS frp, conf, CAST(type AS TINYINT) AS type, "
         "{proc} AS processing, CAST(ti4 AS FLOAT) AS ti4, CAST(ti5 AS FLOAT) AS ti5, "
         "CAST(scan AS FLOAT) AS scan, {track} AS track")
_PART = {"archive": _BASE.format(proc="'SP'", track="CAST(NULL AS FLOAT)"),
         "api": _BASE.format(proc="proc", track="CAST(track AS FLOAT)")}


def _settings() -> dict | None:
    s = config.settings().get("local_archive")
    if not s or not s.get("inventory") or not Path(s["inventory"]).is_file():
        return None
    return s


@lru_cache(maxsize=2)
def _inventory(path: str, mtime: float) -> pd.DataFrame:
    return pd.read_parquet(path)


def _inv() -> pd.DataFrame | None:
    s = _settings()
    if s is None:
        return None
    p = Path(s["inventory"])
    return _inventory(str(p), p.stat().st_mtime)


def enabled() -> bool:
    return _settings() is not None


def years() -> set[int]:
    """Calendar years the yearly archive covers to the end of December."""
    inv = _inv()
    if inv is None:
        return set()
    arch = inv[inv["part"] == "archive"]
    if arch.empty:
        return set()
    first, last = arch["date_min"].min(), arch["date_max"].max()
    last_full = last.year if (last.month, last.day) >= (12, 25) else last.year - 1
    return set(range(first.year, last_full + 1))


def read(bounds, t0: pd.Timestamp, t1: pd.Timestamp, sats) -> pd.DataFrame:
    """Rows with t0 <= acq_time < t1 inside `bounds`, for the given satellites."""
    inv, s = _inv(), _settings()
    if inv is None:
        return pd.DataFrame(columns=store.RAW_COLUMNS)
    w, so, e, n = bounds
    keep = ((inv["date_max"] >= t0.normalize()) & (inv["date_min"] <= t1)
            & (inv["lat_max"] >= so) & (inv["lat_min"] <= n)
            & (inv["lon_max"] >= w) & (inv["lon_min"] <= e))
    files = inv[keep]
    where = (f"lat BETWEEN {so} AND {n} AND lon BETWEEN {w} AND {e} "
             f"AND sat IN {store._in(sats)}")
    parts = []
    con = duckdb.connect()
    try:
        for part, g in files.groupby("part"):
            root = Path(s.get(part, ""))
            lst = [(root / p).as_posix() for p in g["path"]]
            lst = [p for p in lst if Path(p).is_file()]
            if not lst or part not in _PART:
                continue
            parts.append(con.execute(
                f"SELECT * FROM (SELECT {_PART[part]} FROM read_parquet(?, union_by_name=true) WHERE {where}) "
                f"WHERE acq_time >= TIMESTAMP '{t0}' AND acq_time < TIMESTAMP '{t1}'", [lst]).df())
    finally:
        con.close()
    if not parts:
        return pd.DataFrame(columns=store.RAW_COLUMNS)
    df = pd.concat(parts, ignore_index=True) if len(parts) > 1 else parts[0]
    return df[store.RAW_COLUMNS]
