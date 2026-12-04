"""Rebuild the bundled example (hotspots/data/example.parquet and example.json).

The example lets the page show real detections with no download and no internet: the
July 2023 wildfire on Rhodes, Greece. Run this from the repository folder after the
example's tile is in your data folder:

    hotspots fetch --bbox 27.65 35.85 28.3 36.5 --start 2023-07-15 --end 2023-07-31
    python tools/make_example.py

Data: NASA FIRMS (open data; see ATTRIBUTION.md).
"""
from __future__ import annotations

import json
from pathlib import Path

from hotspots import store
from hotspots.regions import Area

NAME = "Rhodes wildfire, July 2023"
NOTE = ("A wildfire burned across the Greek island of Rhodes from 18 July 2023 and forced "
        "the evacuation of about 19,000 people. Step through the days to watch it spread.")
WEST, SOUTH, EAST, NORTH = 27.65, 35.85, 28.3, 36.5
START, END = "2023-07-15", "2023-07-31"
OUT = Path(__file__).resolve().parents[1] / "hotspots" / "data"


def main() -> None:
    area = Area.from_bbox(WEST, SOUTH, EAST, NORTH)
    df = store.detections(area, START, END, satellites=store.SATELLITES)
    if df.empty:
        raise SystemExit("No detections found: fetch the tile first (see the top of this file).")
    n = store.write_tile(df[store.RAW_COLUMNS], OUT / "example.parquet", source="example")
    points = [[SOUTH, WEST], [SOUTH, EAST], [NORTH, EAST], [NORTH, WEST]]
    (OUT / "example.json").write_text(json.dumps(
        {"name": NAME, "note": NOTE, "start": START, "end": END, "points": points}, indent=1), encoding="utf-8")
    print(f"{n} detections written to {OUT}")


if __name__ == "__main__":
    main()
