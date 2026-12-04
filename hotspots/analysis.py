"""One hexagon against the rest: the whole area, its immediate surroundings, its own season.

    compare(area, (lat, lon, km), start, end, satellites, cloud=None) -> dict

The user picks a point and a size. The area is covered with hexagons of exactly that
size (an equal-area grid laid out from the chosen point, so the chosen hexagon is one
cell of it). Three separate questions are then answered, each with its numbers:

1. Against the whole area. Is the hexagon busier than the other hexagons, and when?
2. Against its immediate surroundings: the 18 hexagons in the two rings around it.
   A hot spot inside a region that burns as a whole (farmland in spring) does not stand
   out here; a factory, a flare or a strike site does.
3. Against its own season. When in the year is it active, does that repeat, is it the
   same calendar as the area's, and how does this month compare with the same month in
   other years?

Shared rules:
- Time is cut into periods: weeks when the range is up to 180 days, months otherwise.
- The measure is active days: days with at least one nominal- or high-confidence
  detection. It is far less sensitive than raw counts to one big fire filling many
  pixels, or to the number of satellites flying.
- Questions 1 and 2 compare hexagons within the same period, so the season and the cloud
  of that period are shared by both sides and drop out of the comparison.
- "Stands out" bars are set from the hexagons themselves: every hexagon gets a best score
  over the whole range and the bar is the level only 1 hexagon in 20 reaches. A hexagon
  that burns like the others then stands out in some period about 1 time in 20, however
  many periods are loaded.
- Season and cloud are kept apart. The season is measured from the detections (share of
  the year's active days in the best three months in a row). Cloud is a separate input
  (`cloud`: day, cloud_day, cloud_night as from sources.cloud.daily). It is used only to
  ask whether the quiet months are quiet or merely hidden: the busy and quiet months are
  compared again per clear pass. Winter is often both cloudy and fire-free, so the two
  go together without being the same thing.

Everything here is a description, not a statistical test.
Sea and lakes: with `land` (dry land as from sources.land.within) hexagons that are less
than half land are not compared against, since water never burns and would make every
place on land look busy. Bare rock and desert are not masked and have the same effect,
more weakly; the comparison with the immediate surroundings suffers less from it.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import shapely

from . import store
from .regions import Area, AreaError

MIN_PATCHES = 10
MAX_GRID = 120_000            # hexagons in the grid
CHANCE = 0.05                 # share of hexagons allowed to reach a bar at their best
MIN_ACTIVE = 2                # active days in a period before it can stand out
MIN_PERIODS = 6
MIN_DETECTIONS = 5
MIN_LAND = 0.5                # share of a hexagon that must be dry land for it to count
MIN_NEAR = 6                  # neighbours needed for the surroundings comparison
SEASON_MONTHS = 24            # months loaded before a season is described
SEASON_DAYS = 10              # active days needed for a season
WINDOW = 3                    # months in the season window
KM_DEG = 111.195
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
# axial offsets of the two rings around a hexagon
RING1 = [(1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1)]
RING2 = [(2, 0), (2, -1), (2, -2), (1, -2), (0, -2), (-1, -1), (-2, 0), (-2, 1), (-2, 2), (-1, 2), (0, 2), (1, 1)]
NEAR = RING1 + RING2


def _nice(day: pd.Timestamp) -> str:
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def _pct(x: float) -> str:
    return f"{math.floor(100 * x)}%"


def _span(m0: int) -> str:
    return f"{MONTHS[m0 % 12]}–{MONTHS[(m0 + WINDOW - 1) % 12]}"


# ---------------------------------------------------------------- the hexagon grid
class Grid:
    """Pointy-top hexagons of radius `km` (centre to corner) on a sinusoidal (equal-area)
    projection centred on (lat0, lon0). Hexagon (0, 0) is centred on that point."""

    def __init__(self, lat0: float, lon0: float, km: float):
        self.lat0, self.lon0, self.km = lat0, lon0, km

    def project(self, lon, lat):
        lon, lat = np.asarray(lon, dtype=float), np.asarray(lat, dtype=float)
        return (lon - self.lon0) * KM_DEG * np.cos(np.radians(lat)), (lat - self.lat0) * KM_DEG

    def unproject(self, x, y):
        lat = self.lat0 + np.asarray(y) / KM_DEG
        return self.lon0 + np.asarray(x) / (KM_DEG * np.cos(np.radians(lat))), lat

    def cell(self, lon, lat):
        """Axial hexagon coordinates (q, r) of points."""
        x, y = self.project(lon, lat)
        q = (math.sqrt(3) / 3 * x - y / 3) / self.km
        r = (2 / 3 * y) / self.km
        s = -q - r
        rq, rr, rs = np.round(q), np.round(r), np.round(s)
        dq, dr, ds = np.abs(rq - q), np.abs(rr - r), np.abs(rs - s)
        fix_q = (dq > dr) & (dq > ds)
        fix_r = ~fix_q & (dr > ds)
        rq = np.where(fix_q, -rr - rs, rq)
        rr = np.where(fix_r, -rq - rs, rr)
        return rq.astype(int), rr.astype(int)

    def centre(self, q, r):
        q, r = np.asarray(q, dtype=float), np.asarray(r, dtype=float)
        return self.km * math.sqrt(3) * (q + r / 2), self.km * 1.5 * r

    def corners(self, q, r) -> np.ndarray:
        """Projected corner coordinates, shape (n, 6, 2)."""
        cx, cy = self.centre(q, r)
        a = np.radians(30 + 60 * np.arange(6))
        return np.stack([cx[:, None] + self.km * np.cos(a), cy[:, None] + self.km * np.sin(a)], axis=2)

    def outline(self, q: int, r: int) -> list[list[float]]:
        """Corners of one hexagon as [[lat, lon], ...] for the map."""
        c = self.corners(np.array([q]), np.array([r]))[0]
        lon, lat = self.unproject(c[:, 0], c[:, 1])
        return [[round(float(a), 5), round(float(b), 5)] for a, b in zip(lat, lon)]

    @property
    def km2(self) -> float:
        return 1.5 * math.sqrt(3) * self.km ** 2


def _layout(area: Area, grid: Grid, land=None):
    """Which hexagons lie wholly inside the area and, when `land` is given, are at least
    half dry land. Returns (q0, r0, keep[nr, nq], sea, land share of the chosen hexagon)."""
    planar = shapely.transform(area.geom, lambda c: np.column_stack(grid.project(c[:, 0], c[:, 1])))
    x0, y0, x1, y1 = planar.bounds
    r0, r1 = math.floor(y0 / (1.5 * grid.km)) - 1, math.ceil(y1 / (1.5 * grid.km)) + 1
    qs = [(math.sqrt(3) / 3 * x - y / 3) / grid.km for x in (x0, x1) for y in (y0, y1)]
    q0, q1 = math.floor(min(qs)) - 1, math.ceil(max(qs)) + 1
    nq, nr = q1 - q0 + 1, r1 - r0 + 1
    if nq * nr > MAX_GRID:
        raise AreaError("The hexagon is very small compared with the area. Make it larger, "
                        "or draw a smaller area around it.")
    q, r = np.meshgrid(np.arange(q0, q1 + 1), np.arange(r0, r1 + 1))
    hexes = shapely.polygons(grid.corners(q.ravel(), r.ravel()))
    keep = shapely.covers(planar, hexes)
    if land is None:
        return q0, r0, keep.reshape(nr, nq), 0, None
    ground = shapely.transform(land, lambda c: np.column_stack(grid.project(c[:, 0], c[:, 1])))
    shapely.prepare(ground)
    me = -r0 * nq - q0
    check = keep.copy()
    check[me] = True
    share = np.zeros(len(hexes))
    share[check & shapely.contains_properly(ground, hexes)] = 1.0
    edge = np.flatnonzero(check & (share == 0) & shapely.intersects(ground, hexes))
    share[edge] = shapely.area(shapely.intersection(hexes[edge], ground)) / grid.km2
    dry = share >= MIN_LAND
    return q0, r0, (keep & dry).reshape(nr, nq), int((keep & ~dry).sum()), float(share[me])


def _near_mean(values: np.ndarray, valid: np.ndarray):
    """Mean over the two rings around every hexagon. values[nr, nq, n_periods]; hexagons
    outside the area do not count. Returns (mean, number of neighbours used)."""
    nr, nq = valid.shape
    total = np.zeros(values.shape, dtype=np.float32)
    count = np.zeros((nr, nq), dtype=np.int16)
    for dq, dr in NEAR:
        src_r = slice(max(0, dr), nr + min(0, dr))
        dst_r = slice(max(0, -dr), nr + min(0, -dr))
        src_q = slice(max(0, dq), nq + min(0, dq))
        dst_q = slice(max(0, -dq), nq + min(0, -dq))
        ok = valid[src_r, src_q]
        total[dst_r, dst_q] += values[src_r, src_q] * ok[..., None]
        count[dst_r, dst_q] += ok
    return total / np.maximum(count, 1)[..., None], count


# ---------------------------------------------------------------- reading a pattern
def _pattern(stands: np.ndarray, starts, weekly: bool, end: pd.Timestamp, than: str) -> tuple[str, str, str]:
    """(verdict, headline, sentence) for a row of stand-out flags. `than` names what the
    hexagon was compared with."""
    n, k = len(stands), int(stands.sum())
    unit = "weeks" if weekly else "months"
    if k == 0:
        return "none", f"Like {than}.", f"In none of the {n} {unit} was it clearly busier than {than}."
    if k >= 0.6 * n:
        return ("persistent", "Always hot: a persistent source.",
                f"It stood out from {than} in {k} of {n} {unit}. Fixed sources such as gas flares, steel works, "
                "cement kilns and volcanoes look like this.")
    hit = [starts[j] for j in np.flatnonzero(stands)]
    if not weekly:
        years = sorted({t.year for t in hit})
        by_month = np.bincount([t.month - 1 for t in hit], minlength=12)
        window, m0 = max((sum(by_month[(m + i) % 12] for i in range(4)), m) for m in range(12))
        if len(years) >= 2 and window >= 0.8 * k:
            span = end.year - starts[0].year + 1
            return ("seasonal", "Seasonal: it flares up at the same time of year.",
                    f"It stood out from {than} in {k} of {n} months, {window} of them between {MONTHS[m0]} and "
                    f"{MONTHS[(m0 + 3) % 12]}, in {len(years)} of the {span} years loaded.")
    first, last = np.flatnonzero(stands)[[0, -1]]
    if last - first + 1 <= max(3, round(0.1 * n)):
        a = starts[first]
        b = min(end, (starts[last + 1] if last + 1 < n else end + pd.Timedelta(days=1)) - pd.Timedelta(days=1))
        return ("event", "A one-off event.",
                f"It stood out from {than} only between {_nice(a)} and {_nice(b)} ({k} of {n} {unit}) "
                "and was ordinary the rest of the time.")
    return ("mixed", "It stands out now and then, with no clear pattern.",
            f"It stood out from {than} in {k} of {n} {unit}, spread between {_nice(starts[first])} and "
            f"{_nice(starts[last])}.")


def _odd(value, usual, highest) -> bool:
    """Unusually busy for the time of year: above every other year, and well above the usual."""
    return usual is not None and value > highest and value - usual >= max(4, usual)


def _by_calendar_month(values: np.ndarray, months: np.ndarray) -> np.ndarray:
    """Mean of `values` per calendar month (so half-loaded years do not tilt the result)."""
    total = np.bincount(months, weights=values, minlength=12)
    return total / np.maximum(np.bincount(months, minlength=12), 1)


def _window(profile: np.ndarray) -> tuple[float, int]:
    """Share of the year's activity in the best WINDOW months in a row, and its first month."""
    if profile.sum() <= 0:
        return 0.0, 0
    best, m0 = max((sum(profile[(m + i) % 12] for i in range(WINDOW)), m) for m in range(12))
    return float(best / profile.sum()), m0


def _season(mine: np.ndarray, everyone: np.ndarray, starts, usual, usual_hi, cloud_p, days_p) -> dict:
    """The hexagon's calendar. `everyone` = active hexagon-days of the whole area per month."""
    months = np.array([t.month - 1 for t in starts])
    years = np.array([t.year for t in starts])
    total = int(mine.sum())
    if len(mine) < SEASON_MONTHS:
        return {"verdict": "too_short", "headline": "Load two years or more to see its season.",
                "detail": "A season can only be told from a single busy spell when the same months are seen "
                          "in more than one year."}
    if total < SEASON_DAYS:
        return {"verdict": "not_enough", "headline": "Too few active days to see a season.",
                "detail": f"It had {total} active days in this range."}
    share, m0 = _window(_by_calendar_month(mine.astype(float), months))
    in_window = ((months - m0) % 12) < WINDOW
    per_year = [(mine[(years == y) & in_window].sum(), mine[years == y].sum()) for y in np.unique(years)]
    counted = [(w, t) for w, t in per_year if t >= 3]
    repeat = sum(1 for w, t in counted if w >= 0.5 * t)
    a_share, a_m0 = _window(_by_calendar_month(everyone.astype(float), months))
    out = {"share": round(share, 3), "months": _span(m0), "area_share": round(a_share, 3), "area_months": _span(a_m0)}
    if share >= 0.4 and repeat < 2:
        verdict, headline = "once", f"One busy spell (in {_span(m0)}), not a repeating season."
    elif share >= 0.6:
        verdict, headline = "seasonal", f"Strongly seasonal: busiest in {_span(m0)}."
    elif share >= 0.4:
        verdict, headline = "some", f"Somewhat seasonal: busier in {_span(m0)}."
    else:
        verdict, headline = "flat", "No season: active all year round."
    parts = [f"{_pct(share)} of its active days fall in {_span(m0)} (an even year would give 25%)"
             + (f", and that held in {repeat} of {len(counted)} years." if counted and share >= 0.4 else ".")]
    same = min((m0 - a_m0) % 12, (a_m0 - m0) % 12) <= 1
    if a_share < 0.4:
        parts.append("The area as a whole has no marked season.")
    elif verdict == "flat":
        parts.append(f"The area as a whole peaks in {_span(a_m0)} ({_pct(a_share)}): this place does not follow it.")
    elif same:
        parts.append(f"The area as a whole peaks at the same time ({_span(a_m0)}, {_pct(a_share)}), as vegetation "
                     "and farm burning do.")
    else:
        parts.append(f"The area as a whole peaks in {_span(a_m0)} ({_pct(a_share)}): this place keeps its own calendar.")

    # cloud, kept apart: are the quiet months quiet, or hidden?
    if verdict in ("seasonal", "some"):
        if cloud_p is None or np.isnan(cloud_p).all():
            parts.append('Tick "Cloud when the satellites passed" to check whether cloud explains the quiet months.')
        else:
            known = ~np.isnan(cloud_p)
            inside, outside = in_window & known, ~in_window & known
            clear = (1 - np.nan_to_num(cloud_p)) * days_p
            c_in = float(np.average(cloud_p[inside], weights=days_p[inside])) if inside.any() else float("nan")
            c_out = float(np.average(cloud_p[outside], weights=days_p[outside])) if outside.any() else float("nan")
            out.update(cloud_in=round(c_in, 3), cloud_out=round(c_out, 3))
            if inside.any() and outside.any() and clear[inside].sum() > 0 and clear[outside].sum() > 0:
                text = f"Cloud at pass times averaged {_pct(c_in)} in {_span(m0)} and {_pct(c_out)} in the other months. "
                a_in, a_out = mine[inside].sum(), mine[outside].sum()
                if a_out == 0:
                    text += ("Nothing was seen in the other months although about "
                             f"{_pct(1 - c_out)} of passes had clear sky: the quiet season is real, not hidden.")
                    out["cloud_verdict"] = "real"
                else:
                    raw = (a_in / days_p[inside].sum()) / (a_out / days_p[outside].sum())
                    fair = (a_in / clear[inside].sum()) / (a_out / clear[outside].sum())
                    out.update(ratio=round(float(raw), 2), ratio_clear=round(float(fair), 2))
                    if fair >= 2:
                        text += (f"Per clear pass the busy months are still {fair:.1f} times busier ({raw:.1f} times "
                                 "before allowing for cloud): the season is not a cloud effect.")
                        out["cloud_verdict"] = "real"
                    else:
                        text += (f"Per clear pass the busy months are only {fair:.1f} times busier ({raw:.1f} times "
                                 "before allowing for cloud): much of the quiet season may be cloud hiding fires.")
                        out["cloud_verdict"] = "cloud"
                parts.append(text)

    odd = [(mine[j] - usual[j], j) for j in range(len(mine)) if _odd(mine[j], usual[j], usual_hi[j])]
    if odd:
        top = sorted(odd, reverse=True)[:3]
        parts.append("Unusually busy for the time of year: " + "; ".join(
            f"{MONTHS[starts[j].month - 1]} {starts[j].year} ({int(mine[j])} active days, usually {usual[j]:g})"
            for _, j in sorted(top, key=lambda t: t[1])) + ".")
    return dict(out, verdict=verdict, headline=headline, detail=" ".join(parts))


# ---------------------------------------------------------------- the comparison
def compare(area: Area, hexagon, start, end, satellites=store.VIIRS, df: pd.DataFrame | None = None,
            cloud: pd.DataFrame | None = None, land=None) -> dict:
    lat0, lon0, km = (float(v) for v in hexagon)
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    if not bool(area.contains(np.array([lon0]), np.array([lat0]))[0]):
        raise AreaError("Pick a place inside the area.")
    if not 0.2 <= km <= 500:
        raise AreaError("The hexagon's size must be between 0.2 and 500 km.")
    grid = Grid(lat0, lon0, km)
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
    bounds = [max(start, t) for t in starts] + [end + pd.Timedelta(days=1)]
    days_p = np.array([(bounds[j + 1] - bounds[j]).days for j in range(n_periods)], dtype=float)
    day_no = (df["day"] - start).dt.days.to_numpy()

    q0, r0, keep, n_sea, my_land = _layout(area, grid, land)
    nr, nq = keep.shape
    whole = bool(shapely.covers(area.geom, shapely.polygons([[b, a] for a, b in grid.outline(0, 0)])))
    q, r = grid.cell(df["lon"].to_numpy(), df["lat"].to_numpy())
    iq, ir = q - q0, r - r0
    on_grid = (iq >= 0) & (iq < nq) & (ir >= 0) & (ir < nr)
    cell = np.where(on_grid, ir * nq + iq, 0)
    in_hex = on_grid & (q == 0) & (r == 0)
    valid = keep.copy()
    valid[-r0, -q0] = True                                  # the chosen hexagon counts as a neighbour of others
    others = keep.copy()
    others[-r0, -q0] = False                                # ... and is not one of the hexagons it is compared with
    n_others = int(others.sum())

    if land is None:
        caveats = ["Hexagons over water or bare ground are always quiet, which makes a hexagon on burnable land look "
                   "busier against the whole area than it is."]
    else:
        caveats = [(f"{n_sea:,} hexagons that are mostly sea or lake were left out. " if n_sea else "")
                   + "Hexagons on bare ground are always quiet, which makes a hexagon on burnable land look "
                     "somewhat busier than it is."]
        if my_land < MIN_LAND:
            caveats.append(f"Only {_pct(my_land)} of this hexagon is land.")
    if not whole:
        caveats.append("Part of the hexagon lies outside the area, where nothing is loaded: its numbers are too low.")
    out = {"hex": {"lat": lat0, "lon": lon0, "km": km}, "outline": grid.outline(0, 0),
           "sub_km2": round(grid.km2, 1), "area_km2": round(area.km2, 1), "days": days,
           "period": "week" if weekly else "month", "n_periods": n_periods,
           "detections": int(in_hex.sum()), "active_days": int(len(np.unique(day_no[in_hex]))),
           "daily": np.bincount(day_no[in_hex], minlength=days).tolist(),
           "patches": n_others, "patch_km": round(2 * km, 1), "caveats": caveats, "sea_hexagons": n_sea,
           "land_share": None if my_land is None else round(my_land, 3)}
    if in_hex.any() and "type" in df.columns:
        fixed = float(df["type"].to_numpy()[in_hex].astype(int).__eq__(2).mean())
        volcano = float(df["type"].to_numpy()[in_hex].astype(int).__eq__(1).mean())
        out["static_share"] = round(fixed, 3)
        if fixed >= 0.2:
            out["nasa_note"] = (f"NASA's own screening marks {_pct(fixed)} of these detections as a static land "
                                "source (industry, flares), not a vegetation fire.")
        elif volcano >= 0.2:
            out["nasa_note"] = f"NASA's own screening marks {_pct(volcano)} of these detections as an active volcano."

    def stop(headline, detail):
        blank = {"verdict": "not_enough", "headline": headline, "detail": detail}
        return dict(out, verdict="not_enough", headline=headline, detail=detail, periods=[], near=[],
                    whole=blank, around=None, season=None, outlier_periods=0)

    if n_others < MIN_PATCHES:
        return stop("The area is too small to compare against.",
                    f"Only {n_others} hexagons of this size fit in the rest of the area; at least {MIN_PATCHES} are "
                    "needed. Make the hexagon smaller or the area larger.")

    # active days per hexagon and period
    act = np.zeros((nr * nq, n_periods), dtype=np.float32)
    if on_grid.any():
        pairs = np.unique(np.stack([cell[on_grid], day_no[on_grid], period[on_grid]]), axis=1)   # one per hexagon-day
        np.add.at(act, (pairs[0], pairs[2]), 1)
    counts = np.bincount(cell[on_grid], minlength=nr * nq)
    me = -r0 * nq - q0
    mine = act[me].copy()
    flat_others = others.ravel()
    ref = act[flat_others]

    # 1. against the whole area
    median, p95 = np.median(ref, axis=0), np.quantile(ref, 0.95, axis=0)
    spread = p95 - median + 1
    bar = float(np.quantile(((ref - median) / spread).max(axis=1), 1 - CHANCE))
    stands = ((mine - median) / spread > bar) & (mine >= MIN_ACTIVE)
    rank_days = float((ref.sum(axis=1) < mine.sum()).mean())
    rank_count = float((counts[flat_others] < out["detections"]).mean())
    typical = float(np.median(ref.sum(axis=1)))

    # 2. against the two rings around it
    near_mean, near_n = _near_mean(act.reshape(nr, nq, n_periods), valid)
    score = (act.reshape(nr, nq, n_periods) - near_mean) / (np.sqrt(near_mean) + 1)
    enough = others & (near_n >= len(NEAR) // 2)
    my_near, my_n = near_mean[-r0, -q0], int(near_n[-r0, -q0])
    near_ok = my_n >= MIN_NEAR and enough.sum() >= MIN_PATCHES
    stands_near = np.zeros(n_periods, dtype=bool)
    if near_ok:
        near_bar = float(np.quantile(score[enough].max(axis=1), 1 - CHANCE))
        stands_near = (score[-r0, -q0] > near_bar) & (mine >= MIN_ACTIVE)
    near_cells = [(dq, dr) for dq, dr in NEAR
                  if 0 <= dr - r0 < nr and 0 <= dq - q0 < nq and valid[dr - r0, dq - q0]]

    # 3. against the same calendar month in the other years
    usual, usual_hi = [None] * n_periods, [None] * n_periods
    if not weekly:
        cal = np.array([t.month for t in starts])
        for j in range(n_periods):
            same = (cal == cal[j]) & (np.arange(n_periods) != j) & (days_p >= 25)
            if same.sum() >= 2 and days_p[j] >= 25:
                usual[j], usual_hi[j] = float(np.median(mine[same])), float(mine[same].max())

    cloud_p = None
    if cloud is not None and len(cloud):
        c = cloud.set_index("day")[["cloud_day", "cloud_night"]].mean(axis=1)
        c = c.reindex(pd.date_range(start, end, freq="D"))
        idx = ((c.index - start).days // 7) if weekly else (c.index.year * 12 + c.index.month - 1 - first)
        cloud_p = c.groupby(np.asarray(idx)).mean().reindex(range(n_periods)).to_numpy(dtype=float)

    out.update(
        rank_active_days=round(rank_days, 3), rank_detections=round(rank_count, 3),
        outlier_periods=int(stands.sum()), near_periods=int(stands_near.sum()), near_hexagons=my_n,
        patch_median_active_days=typical, patch_median_detections=float(np.median(counts[flat_others])),
        near=[grid.outline(dq, dr) for dq, dr in near_cells],
        periods=[{"start": t.date().isoformat(), "sub": int(mine[j]), "median": float(median[j]), "p95": float(p95[j]),
                  "near": round(float(my_near[j]), 2) if near_ok else None,
                  "usual": usual[j], "usual_hi": usual_hi[j],
                  "cloud": None if cloud_p is None or np.isnan(cloud_p[j]) else round(float(cloud_p[j]), 3),
                  "stands_out": bool(stands[j]), "stands_near": bool(stands_near[j]),
                  "unusual": bool(_odd(mine[j], usual[j], usual_hi[j]))}
                 for j, t in enumerate(starts)])
    unit = "weeks" if weekly else "months"
    overall = (f"Over the whole range it had {out['active_days']:,} active days ({out['detections']:,} detections); "
               f"the typical hexagon had {typical:g}. It was busier than {_pct(rank_days)} of {n_others:,} hexagons.")

    if out["detections"] < MIN_DETECTIONS:
        return dict(stop("Not enough detections to say.",
                         f"The hexagon holds {out['detections']} nominal- or high-confidence detections in this "
                         "range. " + overall), periods=out["periods"], near=out["near"])

    # the three readings
    if n_periods < MIN_PERIODS:
        whole_r = {"verdict": "too_short",
                   "headline": f"Busier than {_pct(rank_days)} of the other hexagons over these {days} days.",
                   "detail": "The range is too short to tell a one-off event from a place that is always hot: "
                             "load at least six months. " + overall}
    else:
        v, h, s = _pattern(stands, starts, weekly, end, "the other hexagons in the area")
        whole_r = {"verdict": v, "headline": "It burns like the rest of the area." if v == "none" else h,
                   "detail": s + " " + overall}

    if not near_ok:
        around = {"verdict": "not_enough", "headline": "Too close to the edge to compare.",
                  "detail": f"Only {my_n} of the 18 hexagons around it lie inside the area. Pick a place further "
                            "from the edge, or make the hexagon smaller."}
    else:
        gap = mine - my_near
        above = int((gap > 0).sum())
        numbers = (f"It had more active days than the average of the {my_n} hexagons around it in {above} of "
                   f"{n_periods} {unit}; over the whole range {int(mine.sum()):,} active days against {my_near.sum():,.0f}.")
        if n_periods < MIN_PERIODS:
            around = {"verdict": "too_short", "headline": "Compared with the hexagons around it.", "detail": numbers}
        else:
            v, h, s = _pattern(stands_near, starts, weekly, end, "the hexagons around it")
            if v == "none":
                h = "It burns like the ground around it."
            extra = ""
            pos = np.clip(gap, 0, None)
            if not weekly and n_periods >= 12 and pos.sum() >= 5 and v != "none":
                share, m0 = _window(_by_calendar_month(pos.astype(float), np.array([t.month - 1 for t in starts])))
                extra = (f" {_pct(share)} of the gap falls in {_span(m0)}: the difference itself is seasonal."
                         if share >= 0.6 else " The gap is there in every season, so it is not the season that "
                                              "makes the difference." if share < 0.4 else
                         f" The gap is somewhat larger in {_span(m0)} ({_pct(share)} of it).")
            around = {"verdict": v, "headline": h, "detail": s + " " + numbers + extra}

    if weekly:
        season = {"verdict": "too_short", "headline": "Load two years or more to see its season.",
                  "detail": "With up to 180 days loaded the comparison runs by week and no season is worked out."}
    else:
        season = _season(mine, ref.sum(axis=0), starts, usual, usual_hi, cloud_p, days_p)
    return dict(out, whole=whole_r, around=around, season=season,
                verdict=whole_r["verdict"], headline=whole_r["headline"], detail=whole_r["detail"])
