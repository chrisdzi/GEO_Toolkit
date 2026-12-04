"""Where the ground is: land without sea and without lakes.

    within(area) -> shapely geometry (lon/lat) of the dry land inside the area's bounds

Used to leave sea out of comparisons: a patch of sea never burns, so counting it as a
quiet place makes every place on land look busy. Bundled with the package
(hotspots/data/land.parquet, built by tools/make_land.py), so nothing is downloaded.

Source: Natural Earth 1:10m land and lakes, public domain (naturalearthdata.com).
Detail is about 1 km at best: fine for hexagons a few kilometres across, not for telling
a quay from the water beside it. Rivers and lakes under about 20 km2 count as land.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd
import shapely

from ..regions import Area

FILE = Path(__file__).resolve().parents[1] / "data" / "land.parquet"


@lru_cache(maxsize=1)
def _table() -> pd.DataFrame:
    return pd.read_parquet(FILE)


def within(area: Area):
    """Dry land inside the area's bounding box, or None when the mask is not installed."""
    if not FILE.is_file():
        return None
    w, s, e, n = area.bounds
    t = _table()
    hit = t[(t["west"] <= e) & (t["east"] >= w) & (t["south"] <= n) & (t["north"] >= s)]
    box = shapely.box(w, s, e, n)

    def clipped(kind):
        g = shapely.from_wkb(hit.loc[hit["kind"] == kind, "wkb"].to_numpy())
        return shapely.union_all(shapely.intersection(g, box)) if len(g) else shapely.Polygon()
    return shapely.difference(clipped("land"), clipped("lake"))
