"""Where data lives and the few settings there are.

The data folder is, in order: `--data` on the command line, the HOTSPOTS_DATA environment
variable, else `hotspot-data` in the user's home folder. Inside it:

    tiles/<source>/<year>/<tile>.parquet    downloaded detections (permanent)
    recent/world_<24h|7d>.parquet           NASA's newest world files (replaced when stale)
    areas.json                              saved areas
    settings.toml                           optional, never created by the tool
    .env                                    optional, holds FIRMS_MAP_KEY

settings.toml (all keys optional):

    [mirror]
    url = "https://.../year={year}/detections.parquet"

    [local_archive]            # an existing parquet store, read in place, never written
    archive = "D:/firms/archive"      # <Country>/<sensor>_<year>.parquet
    api = "D:/firms/api"              # <SAT>/<year>/*.parquet
    inventory = "D:/firms/inventory.parquet"
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

MIRROR_URL = ("https://data.source.coop/portolan-mirrors/firms-catalog/detections/"
              "year={year}/detections.parquet")
TILE_DEG = 5
PORT = 8780

_data: Path | None = None


def set_data_dir(path: str | os.PathLike | None) -> None:
    global _data
    _data = Path(path).expanduser().resolve() if path else None


def data_dir() -> Path:
    if _data is not None:
        return _data
    env = os.environ.get("HOTSPOTS_DATA")
    return Path(env).expanduser().resolve() if env else Path.home() / "hotspot-data"


def settings() -> dict:
    f = data_dir() / "settings.toml"
    if not f.is_file():
        return {}
    with f.open("rb") as fh:
        return tomllib.load(fh)


def mirror_url() -> str:
    return settings().get("mirror", {}).get("url", MIRROR_URL)


def map_key() -> str | None:
    """The FIRMS key from the environment or a .env file. Never logged, never sent to the page."""
    key = os.environ.get("FIRMS_MAP_KEY")
    if key:
        return key.strip()
    for f in (Path.cwd() / ".env", data_dir() / ".env"):
        if f.is_file():
            for line in f.read_text(encoding="utf-8").splitlines():
                name, _, value = line.partition("=")
                if name.strip() == "FIRMS_MAP_KEY" and value.strip():
                    return value.strip().strip('"').strip("'")
    return None
