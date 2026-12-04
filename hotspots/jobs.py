"""Downloads run one at a time in a background thread, so the page stays usable.

    job = start(units)      # units from store.plan(); only the needed ones are fetched
    status()                # dict for the page: state, done, total, message, errors
    cancel()                # also interrupts the read that is running

A job is always "what is needed minus what is held", so stopping and starting again
continues where it stopped. A tile that fails is reported and skipped; a stale tile that
fails to refresh keeps its old file. History (the mirror) is fetched before the newest
days, because the newest days start where the mirror ends.
"""
from __future__ import annotations

import datetime as dt
import threading
import time

import pandas as pd

from . import config, store
from .sources import mirror, recent

_lock = threading.Lock()
_job: dict = {"state": "idle", "done": 0, "total": 0, "message": "", "errors": [], "rows": 0}
_cancel = threading.Event()
_thread: threading.Thread | None = None
FETCHED = ("mirror", "recent")


def estimate(units: list[store.Unit]) -> dict:
    need = [u for u in units if u.needed and u.source in FETCHED]
    old = sum(u.source == "mirror" for u in need)
    new = len(need) - old
    seconds = old * mirror.SECONDS_PER_UNIT
    if new and config.map_key():
        seconds += new * recent.SECONDS_TILE_API
    elif new:
        seconds += new + (0 if recent.world_is_fresh("7d") else recent.SECONDS_WORLD)
    return {"units": len(units), "to_fetch": len(need), "held": len(units) - len(need),
            "local_years": sorted(u.year for u in units if u.source == "local"),
            "seconds": seconds}


def status() -> dict:
    with _lock:
        return dict(_job, errors=list(_job["errors"]))


def _set(**kw) -> None:
    with _lock:
        _job.update(kw)


def _mirror_reach() -> pd.Timestamp:
    try:
        return mirror.covered_to().tz_localize(None)
    except Exception:                     # mirror unreachable: ask NASA for the last week
        return pd.Timestamp(dt.datetime.now(dt.timezone.utc).date()) - pd.Timedelta(days=7)


def _run(units: list[store.Unit]) -> None:
    t0 = time.time()
    rows = 0
    since = None
    for i, u in enumerate(units):
        if _cancel.is_set():
            break
        dest = store.tile_path(u.source, u.year, u.tile)
        try:
            if u.source == "mirror":
                _set(done=i, message=f"Downloading {u.year}, tile {u.tile}")
                rows += mirror.fetch(u.year, u.tile, dest)
            else:
                _set(done=i, message=f"Downloading the newest days, tile {u.tile}")
                if since is None:
                    since = _mirror_reach()
                rows += recent.fetch(u.tile, dest, since, stop=_cancel.is_set)
        except Exception as e:            # report and carry on with the rest
            if _cancel.is_set():
                break
            with _lock:
                _job["errors"].append(f"{u.year} {u.tile}: {e}")
        _set(rows=rows)
    else:
        errors = status()["errors"]
        msg = f"Downloaded {len(units) - len(errors)} of {len(units)} pieces in {time.time() - t0:.0f} s."
        _set(state="failed" if len(errors) == len(units) and units else "done", done=len(units), message=msg)
        return
    _set(state="cancelled", message="Stopped. What was downloaded is kept.")


def start(units: list[store.Unit]) -> dict:
    """Begin fetching the needed units. Returns the status; refuses while a job is running."""
    global _thread
    need = [u for u in units if u.needed and u.source in FETCHED]
    need.sort(key=lambda u: u.source != "mirror")          # stable: history first
    with _lock:
        if _job["state"] == "running":
            return dict(_job, errors=list(_job["errors"]), refused="A download is already running.")
        _job.update(state="running" if need else "done", done=0, total=len(need), rows=0,
                    message="Starting" if need else "Everything for this area is already on disk.", errors=[])
    if need:
        _cancel.clear()
        _thread = threading.Thread(target=_run, args=(need,), daemon=True, name="hotspots-download")
        _thread.start()
    return status()


def cancel() -> dict:
    _cancel.set()
    mirror.interrupt()
    return status()


def wait(timeout: float | None = None) -> dict:
    """Block until the running job ends (used by the command line and tests)."""
    if _thread is not None:
        _thread.join(timeout)
    return status()
