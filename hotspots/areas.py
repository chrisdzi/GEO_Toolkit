"""Saved areas: named polygons kept in `areas.json` in the data folder.

    load()                 -> [{"name": ..., "points": [[lat, lon], ...]}, ...] sorted by name
    save(name, points)     -> the list after adding or replacing `name`
    delete(name)           -> the list after removing it

The file is plain JSON so it can be edited or copied to another computer by hand.
"""
from __future__ import annotations

import json
import os

from . import config
from .regions import Area

MAX_AREAS = 200
MAX_CORNERS = 2000


def _file():
    return config.data_dir() / "areas.json"


def load() -> list[dict]:
    try:
        items = json.loads(_file().read_text(encoding="utf-8"))["areas"]
        return sorted((a for a in items if isinstance(a.get("name"), str) and isinstance(a.get("points"), list)),
                      key=lambda a: a["name"].lower())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def _write(items: list[dict]) -> list[dict]:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    part = f.with_suffix(".part")
    part.write_text(json.dumps({"areas": items}, indent=1), encoding="utf-8")
    os.replace(part, f)
    return load()


def save(name, points) -> list[dict]:
    """Raises ValueError (or AreaError, a ValueError) with a message for the user."""
    name = " ".join(str(name or "").split())[:60]
    if not name:
        raise ValueError("Give the area a name.")
    try:
        pts = [[round(float(lat), 5), round(float(lon), 5)] for lat, lon in points]
    except (TypeError, ValueError):
        raise ValueError("The area's corners could not be read.") from None
    if not 3 <= len(pts) <= MAX_CORNERS:
        raise ValueError("An area needs between 3 and 2,000 corners.")
    Area.from_geojson({"type": "Polygon", "coordinates": [[[lon, lat] for lat, lon in pts + pts[:1]]]})
    items = [a for a in load() if a["name"].lower() != name.lower()]
    if len(items) >= MAX_AREAS:
        raise ValueError("That is the most areas that can be saved; delete one first.")
    return _write(items + [{"name": name, "points": pts}])


def delete(name) -> list[dict]:
    return _write([a for a in load() if a["name"] != name])
