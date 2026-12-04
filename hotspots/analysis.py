"""A sub-area against its surroundings: is it hot all the time, in season, or once?

    compare(area, sub, start, end, satellites) -> dict   (see the keys at the bottom)

Method, kept simple on purpose:
- The surroundings are the rest of `area`, cut into square patches with the same ground
  area as the sub-area. Patches that touch the sub-area or stick out of the area are left
  out.
- Time is cut into periods: weeks when the range is up to 180 days, months otherwise.
- The measure is active days: days with at least one nominal- or high-confidence
  detection. It is far less sensitive than raw counts to one big fire filling many
  pixels, or to the number of satellites flying.
- In each period every patch, and the sub-area, gets a score: how far its active days
  are above the median patch, in units of the spread between the median and the
  95th-percentile patch.
- The bar for "stands out" comes from the patches themselves: each patch's best score
  over the whole range is taken, and the bar is the level that only 1 patch in 20
  reaches. So a sub-area that burns exactly like its surroundings stands out in some
  period only about 1 time in 20, however many periods are loaded. (A fixed bar per
  period, "busier than 95% of patches", fails here: over 40 months it trips by chance.)
- The pattern of stand-out periods gives the reading:
    persistent   stands out in at least 60% of periods            (a plant, a flare, a volcano)
    seasonal     stands out in the same calendar months in 2+ years
    event        stand-out periods sit in one short run
    none         never stands out: it burns like its surroundings
    mixed        stands out now and then without a pattern
    too_short    fewer than 6 periods: only the overall rank is given
    not_enough   too few detections, or the area is too small to cut 10 patches from

It is a description, not a statistical test, and every sentence carries its numbers.
Known weakness: patches over water or bare rock are always quiet, which makes any
sub-area on burnable land look busier than it is. There is no land mask yet.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import shapely

from . import store
from .regions import Area, AreaError

MIN_PATCHES = 10
MAX_GRID = 250_000
CHANCE = 0.05                 # share of patches allowed to reach the bar at their best
MIN_ACTIVE = 2                # active days in a period before it can stand out
MIN_PERIODS = 6
MIN_DETECTIONS = 5
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _nice(day: pd.Timestamp) -> str:
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def _pct(x: float) -> str:
    return f"{math.floor(100 * x)}%"


def _patches(area: Area, sub: Area):
    """Square patches of the sub-area's size inside the area. Returns (west, south, dx, dy,
    nx, ny, keep) where keep[iy * nx + ix] says whether that square is a usable patch."""
    side = math.sqrt(sub.km2)
    w, s, e, n = area.bounds
    dy = side / 110.57
    dx = side / (111.32 * max(0.05, math.cos(math.radians((s + n) / 2))))
    nx, ny = max(1, math.ceil((e - w) / dx)), max(1, math.ceil((n - s) / dy))
    if nx * ny > MAX_GRID:
        raise AreaError("The sub-area is very small compared with the area. Draw a larger sub-area, "
                        "or a smaller area around it.")
    ix, iy = np.meshgrid(np.arange(nx), np.arange(ny))
    boxes = shapely.box(w + ix * dx, s + iy * dy, w + (ix + 1) * dx, s + (iy + 1) * dy).ravel()
    keep = shapely.covers(area.geom, boxes) & ~shapely.intersects(sub.geom, boxes)
    return w, s, dx, dy, nx, ny, keep, side


def compare(area: Area, sub: Area, start, end, satellites=store.VIIRS, df: pd.DataFrame | None = None) -> dict:
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    inside = sub.geom.intersection(area.geom)
    if inside.is_empty or inside.area < 0.5 * sub.geom.area:
        raise AreaError("Draw the sub-area inside the area.")
    sub = Area.from_geometry(inside)
    if df is None:
        df = store.detections(area, start, end, satellites=satellites, min_conf="n")
    df = df[df["conf"].isin(["n", "h"])]

    days = (end - start).days + 1
    weekly = days <= 180
    if weekly:
        n_periods = math.ceil(days / 7)
        period = ((df["day"] - start).dt.days // 7).to_numpy()
        starts = [start + pd.Timedelta(days=7 * k) for k in range(n_periods)]
    else:
        first = start.year * 12 + start.month - 1
        n_periods = end.year * 12 + end.month - 1 - first + 1
        period = (df["day"].dt.year * 12 + df["day"].dt.month - 1 - first).to_numpy()
        starts = [pd.Timestamp((first + k) // 12, (first + k) % 12 + 1, 1) for k in range(n_periods)]
    day_no = (df["day"] - start).dt.days.to_numpy()
    lon, lat = df["lon"].to_numpy(), df["lat"].to_numpy()

    in_sub = sub.contains(lon, lat)
    out = {"sub_km2": round(sub.km2, 1), "area_km2": round(area.km2, 1), "days": days,
           "period": "week" if weekly else "month", "n_periods": n_periods,
           "detections": int(in_sub.sum()), "active_days": int(len(np.unique(day_no[in_sub]))),
           "daily": np.bincount(day_no[in_sub], minlength=days).tolist(),
           "caveats": ["Patches over water or bare ground are always quiet, which makes a sub-area on "
                       "burnable land look busier than it is."]}

    w, s, dx, dy, nx, ny, keep, side = _patches(area, sub)
    n_patches = int(keep.sum())
    out.update(patches=n_patches, patch_km=round(side, 1))
    if n_patches < MIN_PATCHES:
        return dict(out, verdict="not_enough", periods=[], outlier_periods=0,
                    headline="The area is too small to compare against.",
                    detail=f"Only {n_patches} patches the size of the sub-area fit in the rest of the area; "
                           f"at least {MIN_PATCHES} are needed. Draw a smaller sub-area or a larger area.")

    # active days per patch and period
    ix = np.floor((lon - w) / dx).astype(int).clip(0, nx - 1)
    iy = np.floor((lat - s) / dy).astype(int).clip(0, ny - 1)
    cell = iy * nx + ix
    ok = keep[cell] & ~in_sub
    index = np.full(nx * ny, -1)
    index[keep] = np.arange(n_patches)
    grid = np.zeros((n_patches, n_periods), dtype=int)
    if ok.any():
        pairs = np.unique(np.stack([index[cell[ok]], day_no[ok], period[ok]]), axis=1)  # one per patch-day
        np.add.at(grid, (pairs[0], pairs[2]), 1)
    counts = np.bincount(index[cell[ok]], minlength=n_patches)

    mine = np.zeros(n_periods, dtype=int)
    if in_sub.any():
        sub_days = np.unique(np.stack([day_no[in_sub], period[in_sub]]), axis=1)
        mine = np.bincount(sub_days[1], minlength=n_periods)
    median, p95 = np.median(grid, axis=0), np.quantile(grid, 0.95, axis=0)
    spread = p95 - median + 1
    bar = float(np.quantile(((grid - median) / spread).max(axis=1), 1 - CHANCE))
    stands = ((mine - median) / spread > bar) & (mine >= MIN_ACTIVE)
    k = int(stands.sum())
    rank_days = float((grid.sum(axis=1) < mine.sum()).mean())
    rank_count = float((counts < out["detections"]).mean())
    out.update(
        rank_active_days=round(rank_days, 3), rank_detections=round(rank_count, 3), outlier_periods=k,
        patch_median_active_days=float(np.median(grid.sum(axis=1))), patch_median_detections=float(np.median(counts)),
        periods=[{"start": t.date().isoformat(), "sub": int(m), "median": float(median[j]),
                  "p95": float(p95[j]), "stands_out": bool(stands[j])}
                 for j, (t, m) in enumerate(zip(starts, mine))])
    unit = "weeks" if weekly else "months"
    overall = (f"Over the whole range it had {out['active_days']} active days ({out['detections']:,} detections); "
               f"the typical patch of the same size had {out['patch_median_active_days']:g}. "
               f"It was busier than {_pct(rank_days)} of {n_patches} patches.")

    def done(verdict, headline, detail=""):
        return dict(out, verdict=verdict, headline=headline, detail=(detail + " " + overall).strip())

    if out["detections"] < MIN_DETECTIONS:
        return done("not_enough", "Not enough detections to say.",
                    f"The sub-area holds {out['detections']} nominal- or high-confidence detections in this range.")
    if n_periods < MIN_PERIODS:
        return done("too_short", f"Busier than {_pct(rank_days)} of same-size patches over these {days} days.",
                    "The range is too short to tell a one-off event from a place that is always hot: "
                    "load at least six months.")
    if k == 0:
        return done("none", "It burns like its surroundings.",
                    f"In none of the {n_periods} {unit} was it clearly busier than the same-size patches around it.")
    if k >= 0.6 * n_periods:
        return done("persistent", "Always hot: a persistent source.",
                    f"It stood out from its surroundings in {k} of {n_periods} {unit}. Fixed sources such as "
                    "gas flares, steel works, cement kilns and volcanoes look like this.")
    hit = [starts[j] for j in np.flatnonzero(stands)]
    if not weekly:
        years = sorted({t.year for t in hit})
        by_month = np.bincount([t.month - 1 for t in hit], minlength=12)
        window, m0 = max((sum(by_month[(m + i) % 12] for i in range(4)), m) for m in range(12))
        if len(years) >= 2 and window >= 0.8 * k:
            span = end.year - start.year + 1
            last = (m0 + 3) % 12
            return done("seasonal", "Seasonal: it flares up at the same time of year.",
                        f"It stood out in {k} of {n_periods} months, {window} of them between {MONTHS[m0]} and "
                        f"{MONTHS[last]}, in {len(years)} of the {span} years loaded.")
    first_hit, last_hit = np.flatnonzero(stands)[[0, -1]]
    run = last_hit - first_hit + 1
    if run <= max(3, round(0.1 * n_periods)):
        a = starts[first_hit]
        b = min(end, (starts[last_hit + 1] if last_hit + 1 < n_periods else end + pd.Timedelta(days=1)) - pd.Timedelta(days=1))
        return done("event", "A one-off event.",
                    f"It stood out from its surroundings only between {_nice(a)} and {_nice(b)} "
                    f"({k} of {n_periods} {unit}) and was ordinary the rest of the time.")
    return done("mixed", "It stands out now and then, with no clear pattern.",
                f"It stood out in {k} of {n_periods} {unit}, spread between {_nice(starts[first_hit])} and "
                f"{_nice(starts[last_hit])}.")
