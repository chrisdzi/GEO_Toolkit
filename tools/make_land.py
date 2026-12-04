"""Rebuild the bundled land mask (hotspots/data/land.parquet).

Source: Natural Earth 1:10m physical vectors, public domain (naturalearthdata.com),
taken as GeoJSON from https://github.com/nvkelso/natural-earth-vector. Two layers are
used: land (which counts lakes as land) and lakes.

    python tools/make_land.py

The file holds one row per polygon: kind ("land" or "lake"), its bounding box, and the
outline as WKB with coordinates rounded to 4 decimals (about 10 m, far finer than the
1:10m source). Lakes under MIN_LAKE_KM2 are left out.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import requests
import shapely

BASE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/"
LAYERS = {"land": "ne_10m_land.geojson", "lake": "ne_10m_lakes.geojson"}
MIN_LAKE_KM2 = 20
OUT = Path(__file__).resolve().parents[1] / "hotspots" / "data" / "land.parquet"


def polygons(name: str) -> np.ndarray:
    r = requests.get(BASE + name, timeout=(15, 300))
    r.raise_for_status()
    features = r.json()["features"]
    geoms = shapely.from_geojson([json.dumps(f["geometry"]) for f in features])
    parts = shapely.get_parts(shapely.make_valid(geoms))
    parts = parts[shapely.get_type_id(parts) == 3]                     # polygons only
    return shapely.transform(parts, lambda c: np.round(c, 4))


def main() -> None:
    kinds, geoms = [], []
    for kind, name in LAYERS.items():
        g = polygons(name)
        if kind == "lake":                                             # rough size, degrees to km
            b = shapely.bounds(g)
            km2 = shapely.area(g) * 111.2 ** 2 * np.cos(np.radians((b[:, 1] + b[:, 3]) / 2))
            g = g[km2 >= MIN_LAKE_KM2]
        g = g[~shapely.is_empty(g)]
        kinds += [kind] * len(g)
        geoms.append(g)
        print(kind, len(g), "polygons")
    g = np.concatenate(geoms)
    b = shapely.bounds(g).astype("float32")
    table = pa.table({"kind": kinds, "west": b[:, 0], "south": b[:, 1], "east": b[:, 2], "north": b[:, 3],
                      "wkb": shapely.to_wkb(g)})
    table = table.replace_schema_metadata({"source": "Natural Earth 1:10m land and lakes, public domain"})
    pq.write_table(table, OUT, compression="zstd", compression_level=19)
    print(OUT, f"{OUT.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
