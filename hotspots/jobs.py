"""Downloads run one at a time in a background thread, so the page stays usable.

    job = start(units)      # units from store.plan(); only the needed ones are fetched
    status()                # dict for the page: state, done, total, message, errors
    cancel()

A job is always "what is needed minus what is held", so stopping and starting again
continues where it stopped. A tile that fails is reported and skipped; a stale tile that
fails to refresh keeps its old file.
"""
from __future__ import annotations

import threading
import time

from . import store
from .sources import mirror

_lock = threading.Lock()
_job: dict = {"state": "idle", "done": 0, "total": 0, "message": "", "errors": [], "rows": 0}
_cancel = threading.Event()
_thread: threading.Thread | None = None


def estimate(units: list[store.Unit]) -> dict:
    need = [u for u in units if u.needed]
    return {"units": len(units), "to_fetch": len(need), "held": len(units) - len(need),
            "local_years": sorted(u.year for u in units if u.source == "local"),
            "seconds": len(need) * mirror.SECONDS_PER_UNIT}


def status() -> dict:
    with _lock:
        return dict(_job, errors=list(_job["errors"]))


def _set(**kw) -> None:
    with _lock:
        _job.update(kw)


def _run(units: list[store.Unit]) -> None:
    t0 = time.time()
    rows = 0
    for i, u in enumerate(units):
        if _cancel.is_set():
            _set(state="cancelled", message=f"Stopped after {i} of {len(units)}. What was downloaded is kept.")
            return
        _set(done=i, message=f"Downloading {u.year}, tile {u.tile}")
        try:
            rows += mirror.fetch(u.year, u.tile, store.tile_path(u.source, u.year, u.tile))
        except Exception as e:            # report and carry on with the rest
            with _lock:
                _job["errors"].append(f"{u.year} {u.tile}: {e}")
        _set(rows=rows)
    errors = status()["errors"]
    msg = f"Downloaded {len(units) - len(errors)} of {len(units)} pieces in {time.time() - t0:.0f} s."
    _set(state="failed" if len(errors) == len(units) and units else "done", done=len(units), message=msg)


def start(units: list[store.Unit]) -> dict:
    """Begin fetching the needed units. Returns the status; refuses while a job is running."""
    global _thread
    need = [u for u in units if u.needed and u.source == "mirror"]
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
    return status()


def wait(timeout: float | None = None) -> dict:
    """Block until the running job ends (used by the command line and tests)."""
    if _thread is not None:
        _thread.join(timeout)
    return status()
