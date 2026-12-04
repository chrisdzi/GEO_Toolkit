"""How much of an area was under cloud when the satellites passed, day by day.

FIRMS files carry no cloud information, so an empty day can mean "no fire" or "could not
see". This module estimates the second from a weather model: Open-Meteo's historical
archive (ERA5 and newer models, hourly cloud cover, no key; https://open-meteo.com,
data CC BY 4.0, free for non-commercial use).

    daily(area, start, end) -> DataFrame: day, cloud_day, cloud_night (0..1), cells

Method:
- the area is sampled at up to 9 points on a fixed quarter-degree grid (one point for a
  small area), so two areas that overlap share downloads;
- per point, cloud cover is read at the hours the VIIRS satellites pass: about 13:30
  (the mean of 13:00 and 14:00 local solar time) and about 01:30 (01:00 and 02:00);
- the area's value is the mean over its points: the expected share of the area covered.

It is a model estimate at 10-25 km detail, not the satellite's own cloud mask. Thin cloud
that a fire still shines through counts as cloud; smoke does not count at all.

Cache: cloud/<year>/<cell>.parquet in the data folder, one row per local day. A file
that exists is held; the current year's files are fetched again when 12 hours old.
Only the sample points' coordinates and the dates are sent to Open-Meteo.
"""
from __future__ import annotations

import datetime as dt
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import requests
from shapely.geometry import box

from .. import config
from ..regions import Area

URL = "https://archive-api.open-meteo.com/v1/archive"
STEP = 0.25                   # degrees between sample points
MAX_CELLS = 9
MAX_CELL_YEARS = 90           # points x years fetched for one request from the page
FIRST_YEAR = 2000
REFRESH_HOURS = 12
DAY_HOURS, NIGHT_HOURS = (13, 14), (1, 2)        # local solar hours around the VIIRS passes
AGENT = {"User-Agent": "hotspot-explorer"}


class CloudError(RuntimeError):
    pass


def cell_name(lat: float, lon: float) -> str:
    return f"{'N' if lat >= 0 else 'S'}{abs(lat):05.2f}{'E' if lon >= 0 else 'W'}{abs(lon):06.2f}"


def cells(area: Area, limit: int = MAX_CELLS) -> list[tuple[float, float]]:
    """Sample points (lat, lon) for the area: centres of the quarter-degree grid squares it
    touches, thinned evenly to `limit`."""
    w, s, e, n = area.bounds
    lats = np.arange(math.floor(s / STEP), math.floor(n / STEP) + 1) * STEP + STEP / 2
    lons = np.arange(math.floor(w / STEP), math.floor(e / STEP) + 1) * STEP + STEP / 2
    h = STEP / 2
    pts = [(float(la), float(lo)) for la in lats for lo in lons
           if area.geom.intersects(box(lo - h, la - h, lo + h, la + h))]
    if len(pts) > limit:
        pts = [pts[i] for i in np.linspace(0, len(pts) - 1, limit).round().astype(int)]
    return pts


def _path(year: int, lat: float, lon: float) -> Path:
    return config.data_dir() / "cloud" / str(year) / f"{cell_name(lat, lon)}.parquet"


def _held(p: Path, year: int, now: dt.datetime) -> bool:
    if not p.is_file():
        return False
    if year < now.year:
        return True
    try:
        fetched = dt.datetime.fromisoformat(pq.read_schema(p).metadata[b"hotspots.fetched"].decode())
    except Exception:
        return False
    return now - fetched < dt.timedelta(hours=REFRESH_HOURS)


def to_daily(times, cover, lon: float) -> pd.DataFrame:
    """Hourly UTC cloud cover (%) at a longitude -> one row per local solar day with the
    cover around the day pass and the night pass, as fractions (NaN where missing)."""
    t = pd.to_datetime(pd.Series(times)) + pd.Timedelta(seconds=round(lon * 240))
    df = pd.DataFrame({"day": t.dt.normalize(), "hour": t.dt.hour,
                       "v": pd.to_numeric(pd.Series(cover), errors="coerce") / 100.0})
    d = df[df["hour"].isin(DAY_HOURS)].groupby("day")["v"].mean().rename("cloud_day")
    n = df[df["hour"].isin(NIGHT_HOURS)].groupby("day")["v"].mean().rename("cloud_night")
    return pd.concat([d, n], axis=1).reset_index().astype({"cloud_day": "float32", "cloud_night": "float32"})


def _download(points: list[tuple[float, float]], first: dt.date, last: dt.date) -> list[dict]:
    params = {"latitude": ",".join(f"{la:.3f}" for la, _ in points),
              "longitude": ",".join(f"{lo:.3f}" for _, lo in points),
              "start_date": first.isoformat(), "end_date": last.isoformat(),
              "hourly": "cloud_cover", "timezone": "GMT"}
    try:
        r = requests.get(URL, params=params, timeout=(15, 180), headers=AGENT)
    except requests.RequestException as e:
        raise CloudError(f"Could not reach the cloud service (Open-Meteo): {type(e).__name__}") from None
    try:
        data = r.json()
    except ValueError:
        raise CloudError(f"The cloud service answered {r.status_code} with something unreadable.") from None
    if r.status_code != 200 or (isinstance(data, dict) and data.get("error")):
        reason = data.get("reason", "") if isinstance(data, dict) else ""
        raise CloudError(f"The cloud service refused the request ({r.status_code}). {reason}".strip())
    return data if isinstance(data, list) else [data]


def _write(df: pd.DataFrame, p: Path, now: dt.datetime) -> None:
    table = pa.Table.from_pandas(df, preserve_index=False).replace_schema_metadata(
        {"hotspots.fetched": now.isoformat(timespec="seconds"), "hotspots.source": "open-meteo archive"})
    p.parent.mkdir(parents=True, exist_ok=True)
    part = p.with_suffix(".part")
    pq.write_table(table, part, compression="zstd")
    part.replace(p)


def fetch(points: list[tuple[float, float]], years: list[int], now: dt.datetime | None = None) -> int:
    """Download what is not held for these points and years. Returns the number of
    point-years written. One request covers all points that miss anything."""
    now = now or dt.datetime.now(dt.timezone.utc)
    missing = {(p, y) for p in points for y in years if not _held(_path(y, *p), y, now)}
    if not missing:
        return 0
    pts = sorted({p for p, _ in missing})
    ys = sorted({y for _, y in missing})
    # a day either side, because a local day is cut from two UTC days
    first = dt.date(ys[0], 1, 1) - dt.timedelta(days=1)
    last = min(dt.date(ys[-1], 12, 31) + dt.timedelta(days=1), now.date())
    for (lat, lon), reply in zip(pts, _download(pts, first, last)):
        hourly = reply.get("hourly") or {}
        if "time" not in hourly or "cloud_cover" not in hourly:
            raise CloudError("The cloud service's answer does not have the expected layout.")
        daily = to_daily(hourly["time"], hourly["cloud_cover"], lon)
        for y in ys:
            if ((lat, lon), y) in missing:
                part = daily[(daily["day"].dt.year == y) & (daily["day"] <= pd.Timestamp(now.date()))]
                _write(part, _path(y, lat, lon), now)
    return len(missing)


def daily(area: Area, start, end, download: bool = True, now: dt.datetime | None = None) -> pd.DataFrame:
    """Share of the area under cloud at the day pass and the night pass, per local day.
    Columns: day, cloud_day, cloud_night (0..1, NaN where unknown), cells (points used)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    years = [y for y in range(max(FIRST_YEAR, start.year), min(end.year, now.year) + 1)]
    days = pd.DataFrame({"day": pd.date_range(start, end, freq="D")})
    if not years:
        return days.assign(cloud_day=np.nan, cloud_night=np.nan, cells=0)
    points = cells(area, max(1, min(MAX_CELLS, MAX_CELL_YEARS // len(years))))
    if download:
        fetch(points, years, now)
    parts = []
    for p in points:
        files = [f for f in (_path(y, *p) for y in years) if f.is_file()]
        if files:
            parts.append(pd.concat([pd.read_parquet(f) for f in files], ignore_index=True))
    if not parts:
        return days.assign(cloud_day=np.nan, cloud_night=np.nan, cells=0)
    mean = pd.concat(parts, ignore_index=True).groupby("day")[["cloud_day", "cloud_night"]].mean().reset_index()
    return days.merge(mean, on="day", how="left").assign(cells=len(parts))
