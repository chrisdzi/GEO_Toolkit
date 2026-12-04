"""An area of interest: a polygon in longitude/latitude.

    area = Area.from_geojson({"type": "Polygon", "coordinates": [[[lon, lat], ...]]})
    area.bounds            (west, south, east, north)
    area.contains(lon, lat)   numpy mask
    area.km2
    area.tiles()           the fixed 5-degree tiles it touches, as (south, west) corners

Areas that cross the date line (180 degrees) are refused for now.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import box, shape
from shapely.geometry.base import BaseGeometry

from . import config

EARTH_KM = 6371.0088


class AreaError(ValueError):
    """The shape cannot be used; the message is written for the person who drew it."""


def tile_name(south: int, west: int) -> str:
    return f"{'N' if south >= 0 else 'S'}{abs(south):02d}{'E' if west >= 0 else 'W'}{abs(west):03d}"


def tile_bounds(name: str) -> tuple[float, float, float, float]:
    south = int(name[1:3]) * (1 if name[0] == "N" else -1)
    west = int(name[4:7]) * (1 if name[3] == "E" else -1)
    return (west, south, west + config.TILE_DEG, south + config.TILE_DEG)


def _ring_km2(coords) -> float:
    """Area of a ring on a sphere (lon/lat degrees), by the trapezoid rule in sin(latitude)."""
    lon = np.radians(np.asarray([c[0] for c in coords], dtype="float64"))
    lat = np.radians(np.asarray([c[1] for c in coords], dtype="float64"))
    total = np.sum((lon[1:] - lon[:-1]) * (2 + np.sin(lat[:-1]) + np.sin(lat[1:])))
    return abs(float(total)) * EARTH_KM ** 2 / 2


@dataclass(frozen=True)
class Area:
    geom: BaseGeometry

    @classmethod
    def from_geojson(cls, obj: dict) -> "Area":
        if not isinstance(obj, dict):
            raise AreaError("The area must be a polygon.")
        if obj.get("type") == "Feature":
            obj = obj["geometry"]
        if obj.get("type") not in ("Polygon", "MultiPolygon"):
            raise AreaError("The area must be a polygon.")
        try:
            g = shape(obj)
        except Exception as e:
            raise AreaError(f"The area could not be read: {e}") from None
        return cls.from_geometry(g)

    @classmethod
    def from_bbox(cls, west: float, south: float, east: float, north: float) -> "Area":
        if west >= east or south >= north:
            raise AreaError("The box needs west < east and south < north.")
        return cls.from_geometry(box(west, south, east, north))

    @classmethod
    def from_geometry(cls, g: BaseGeometry) -> "Area":
        if g.is_empty:
            raise AreaError("The area is empty.")
        if not g.is_valid:
            g = shapely.make_valid(g)
            if g.geom_type not in ("Polygon", "MultiPolygon"):
                raise AreaError("The area's outline crosses itself; draw it again without crossing lines.")
        w, s, e, n = g.bounds
        if w < -180 or e > 180 or s < -90 or n > 90:
            raise AreaError("The area crosses the date line (180 degrees), which is not supported yet. "
                            "Draw it on one side of the line.")
        if g.area == 0:
            raise AreaError("The area has no size.")
        return cls(g)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        return self.geom.bounds

    @property
    def km2(self) -> float:
        polys = self.geom.geoms if self.geom.geom_type == "MultiPolygon" else [self.geom]
        return sum(_ring_km2(p.exterior.coords) - sum(_ring_km2(h.coords) for h in p.interiors)
                   for p in polys)

    def contains(self, lon, lat) -> np.ndarray:
        # intersects, not contains: a point exactly on the outline belongs to the area
        return shapely.intersects_xy(self.geom, np.asarray(lon, dtype="float64"),
                                     np.asarray(lat, dtype="float64"))

    def tiles(self) -> list[str]:
        d = config.TILE_DEG
        w, s, e, n = self.bounds
        out = []
        for south in range(math.floor(s / d) * d, math.ceil(n / d) * d, d):
            for west in range(math.floor(w / d) * d, math.ceil(e / d) * d, d):
                if self.geom.intersects(box(west, south, west + d, south + d)):
                    out.append(tile_name(south, west))
        return out
