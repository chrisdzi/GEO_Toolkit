"""Command line.

    hotspots serve [--port 8780] [--data DIR] [--no-browser]
    hotspots fetch --bbox WEST SOUTH EAST NORTH --start 2024-01-01 --end 2024-12-31 [--data DIR]
"""
from __future__ import annotations

import argparse
import sys
import time

from . import __version__, config


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="hotspots", description="Explore NASA FIRMS fire detections locally.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="start the local page")
    s.add_argument("--port", type=int, default=config.PORT)
    s.add_argument("--data", help="data folder (default: hotspot-data in your home folder)")
    s.add_argument("--no-browser", action="store_true", help="do not open the browser")

    f = sub.add_parser("fetch", help="download detections for a box")
    f.add_argument("--bbox", nargs=4, type=float, required=True, metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    f.add_argument("--start", required=True)
    f.add_argument("--end", required=True)
    f.add_argument("--data")

    a = p.parse_args(argv)
    config.set_data_dir(a.data)

    if a.cmd == "serve":
        from . import server
        server.serve(a.port, open_browser=not a.no_browser)
        return 0

    from . import jobs, store
    from .regions import Area, AreaError
    try:
        area = Area.from_bbox(*a.bbox)
    except AreaError as e:
        print(e, file=sys.stderr)
        return 2
    units = store.plan(area, a.start, a.end)
    est = jobs.estimate(units)
    print(f"{est['units']} pieces needed, {est['held']} on disk, {est['to_fetch']} to download "
          f"(about {est['seconds']} s). Data folder: {config.data_dir()}")
    jobs.start(units)
    while jobs.status()["state"] == "running":
        time.sleep(1)
        st = jobs.status()
        print(f"  {st['done']}/{st['total']}  {st['message']}", flush=True)
    st = jobs.status()
    print(st["message"])
    for e in st["errors"]:
        print("  failed:", e, file=sys.stderr)
    return 1 if st["state"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
