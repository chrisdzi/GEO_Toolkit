"""Every data source and map layer the tool knows about, working or not.

The page builds its checklist and the "Data sources" tab from catalog(). To add a source:
write a module here with `fetch(...)`, add an entry below, and document it in
docs/DATA_SOURCES.md under the same anchor.

status: "connected" (works now), "needs_key" (works once a key is added),
        "planned" (not built yet; shown greyed out).
"""
from __future__ import annotations

from .. import config
from . import local_archive


def catalog() -> list[dict]:
    key = config.map_key() is not None
    return [
        {"id": "viirs", "group": "detections", "title": "VIIRS fire detections",
         "detail": "375 m pixels. Satellites NOAA-20, NOAA-21, and S-NPP until Nov 2026.",
         "satellites": ["N20", "N21", "SNPP"], "status": "connected", "anchor": "firms"},
        {"id": "modis", "group": "detections", "title": "MODIS fire detections",
         "detail": "1 km pixels, back to 2000. Satellites Aqua, and Terra until Dec 2026.",
         "satellites": ["Aqua", "Terra"], "status": "connected", "anchor": "firms"},
        {"id": "recent", "group": "detections", "title": "Newest days and the last 24 hours",
         "detail": "Provisional detections straight from NASA, for the days the public copy does not have yet.",
         "status": "connected", "anchor": "recent"},
        {"id": "cloud", "group": "context", "title": "Cloud when the satellites passed",
         "detail": "Share of your area under cloud at pass times, from the Open-Meteo weather archive. No key.",
         "status": "connected", "anchor": "cloud"},
        {"id": "gibs", "group": "imagery", "title": "Daily photo from space",
         "detail": "NASA's true-colour image of the selected day, streamed under the dots. Nothing is stored.",
         "status": "connected", "anchor": "imagery"},
        {"id": "firms_key", "group": "access", "title": "NASA FIRMS key",
         "detail": "Free and optional. Makes the newest days quicker to fetch.",
         "status": "connected" if key else "needs_key", "anchor": "firms-key"},
        {"id": "local_archive", "group": "access", "title": "Archive on this computer",
         "detail": "Years already held in a local bulk copy are not downloaded again.",
         "status": "connected" if local_archive.enabled() else "off", "anchor": "local-archive"},
        {"id": "ecostress", "group": "planned", "title": "ECOSTRESS surface temperature",
         "detail": "70 m thermal images from the space station. Needs a NASA Earthdata login.",
         "status": "planned", "anchor": "ecostress"},
        {"id": "sentinel2", "group": "planned", "title": "Sentinel-2 images by date",
         "detail": "10 m optical images every few days. Needs a free Copernicus account.",
         "status": "planned", "anchor": "sentinel-2"},
        {"id": "sentinel1", "group": "planned", "title": "Sentinel-1 radar",
         "detail": "Radar images that see through cloud. (Sentinel-2 has no radar; Sentinel-1 is the radar mission.)",
         "status": "planned", "anchor": "sentinel-1"},
    ]
