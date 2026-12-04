"""History without a key: the public FIRMS mirror on Source Cooperative.

The Portolan project (https://github.com/portolan-mirrors/firms-catalog) republishes the
whole FIRMS archive as one GeoParquet file per year, sorted in space, so reading one
5-degree tile of one year transfers a few megabytes and takes a few seconds. Data: NASA
FIRMS, released by the mirror as CC0.

    fetch(year, tile, dest) -> rows written

The mirror is run by volunteers: every read is checked against the columns this code
expects before anything is written, and the address can be changed in settings.toml.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import duckdb
import pandas as pd

from .. import config, store
from ..regions import tile_bounds

NEEDED = {"geometry", "acq_datetime", "satellite", "quality", "daynight", "confidence",
          "confidence_pct", "frp", "scan", "track", "type", "bright_ti4", "bright_ti5",
          "brightness", "bright_t31"}
SATELLITE = {"Suomi-NPP": "SNPP", "NOAA-20": "N20", "NOAA-21": "N21", "Terra": "Terra", "Aqua": "Aqua"}
SECONDS_PER_UNIT = 8          # measured: 4-10 s for one tile-year, more where fires are dense


class MirrorError(RuntimeError):
    pass


def _connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    try:
        con.execute("INSTALL httpfs; LOAD httpfs; INSTALL spatial; LOAD spatial;")
        con.execute("SET http_timeout = 60000; SET http_retries = 3;")
    except Exception as e:
        con.close()
        raise MirrorError("Could not load DuckDB's web and map extensions (they are downloaded "
                          f"once, so the first use needs internet): {e}") from None
    return con


def _select(url: str, bounds) -> str:
    w, s, e, n = bounds
    sat = "CASE satellite " + " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in SATELLITE.items()) + " END"
    # Keep ST_Intersects as the only filter: with any other condition on the position
    # DuckDB stops using the file's spatial index and reads the whole year (measured:
    # 4 s against 20 s to several minutes). The tile's exact edges are cut in _read().
    return f"""
          SELECT ST_Y(geometry) AS lat, ST_X(geometry) AS lon, acq_datetime AS acq_time,
                 {sat} AS satellite, daynight = 'N' AS night, CAST(frp AS FLOAT) AS frp,
                 CASE WHEN confidence IN ('l', 'n', 'h') THEN confidence
                      WHEN confidence_pct IS NULL THEN 'n'
                      WHEN confidence_pct < 30 THEN 'l' WHEN confidence_pct < 80 THEN 'n' ELSE 'h' END AS conf,
                 CAST(coalesce(type, -1) AS TINYINT) AS type, upper(quality) AS processing,
                 CAST(coalesce(bright_ti4, brightness) AS FLOAT) AS ti4,
                 CAST(coalesce(bright_ti5, bright_t31) AS FLOAT) AS ti5,
                 CAST(scan AS FLOAT) AS scan, CAST(track AS FLOAT) AS track
          FROM read_parquet('{url}')
          WHERE ST_Intersects(geometry, ST_MakeEnvelope({w}, {s}, {e}, {n}))"""


def _read(con, url: str, bounds) -> pd.DataFrame:
    """One file's rows inside a tile: south and west edges included, north and east not,
    so a detection on a tile edge lands in exactly one tile."""
    w, s, e, n = bounds
    df = con.execute(_select(url, bounds)).df()
    keep = (df["lat"] >= s) & (df["lat"] < n) & (df["lon"] >= w) & (df["lon"] < e) & df["satellite"].notna()
    return df[keep]


def _check(con, url: str) -> None:
    have = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{url}')").fetchall()}
    missing = NEEDED - have
    if missing:
        raise MirrorError("The mirror's file layout has changed (missing: "
                          f"{', '.join(sorted(missing))}). Nothing was saved. Update the tool, "
                          "or use a FIRMS key instead.")


def fetch(year: int, tile: str, dest: Path) -> int:
    """Download one tile-year into `dest`. Raises MirrorError with a message for the user."""
    url = config.mirror_url().format(year=year)
    con = _connect()
    try:
        try:
            _check(con, url)
            frames = [_read(con, url, tile_bounds(tile))]
        except MirrorError:
            raise
        except Exception as e:
            raise MirrorError(f"Could not read {year} from the mirror: {str(e).splitlines()[0][:200]}") from None
        if year >= dt.datetime.now(dt.timezone.utc).year:
            # the running year also has a small file of the newest days; absent for past years
            live = url.rsplit("/", 1)[0] + "/live.parquet"
            try:
                frames.append(_read(con, live, tile_bounds(tile)))
            except Exception:
                pass
    finally:
        con.close()
    df = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]
    df = df.drop_duplicates(["satellite", "acq_time", "lat", "lon"])
    bad = set(df["processing"].unique()) - {"SP", "NRT"}
    if bad:
        raise MirrorError(f"The mirror returned an unknown quality flag ({sorted(bad)}). Nothing was saved.")
    last = df["acq_time"].max() if len(df) else None
    return store.write_tile(df, dest, source="mirror", url=url, last_time="" if last is None else last.isoformat())
