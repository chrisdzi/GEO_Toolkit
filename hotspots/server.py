"""The local server behind the page (Python standard library only).

  GET  /api/meta      data folder, today's date, satellites, sources and their status
  POST /api/plan      {geometry, start, end}  -> what is on disk, what would be downloaded
  POST /api/fetch     {geometry, start, end}  -> starts the download job
  GET  /api/job       progress of the download job
  POST /api/cancel    stops it
  POST /api/points    {geometry, start, end, satellites} -> the area's detections (binary)
  GET  /api/last24    the whole world's detections of the last 24 hours (binary)
  POST /api/cloud     {geometry, start, end} -> share of the area under cloud at pass times, per day
  POST /api/compare   {geometry, hex: {lat, lon, km}, start, end, satellites} -> one hexagon against the rest
  GET  /api/areas     saved areas;  POST /api/areas {name, points};  POST /api/areas/delete {name}

It listens on 127.0.0.1 only. Requests whose Host is not this server, and POSTs that come
from another web page, are refused, so no site you visit can drive it. The FIRMS key is
never sent to the page.
"""
from __future__ import annotations

import datetime as dt
import json
import mimetypes
import struct
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import pandas as pd

from . import __version__, analysis, areas, config, jobs, sources, store
from .regions import Area, AreaError
from .sources import cloud as cloud_source
from .sources import land as land_source
from .sources import recent

STATIC = Path(__file__).parent / "static"
MAX_BODY = 2_000_000            # bytes; a polygon is a few kilobytes
MAX_POINTS = 3_000_000          # rows sent to the page in one go
MAX_UNITS = 600                 # tile-years in one download (about an hour)
SAT_INFO = [
    {"id": "N20", "label": "NOAA-20", "sensor": "VIIRS", "pixel": "375 m", "from": "2018-04-01", "to": None},
    {"id": "N21", "label": "NOAA-21", "sensor": "VIIRS", "pixel": "375 m", "from": "2023-03-01", "to": None},
    {"id": "SNPP", "label": "S-NPP", "sensor": "VIIRS", "pixel": "375 m", "from": "2012-01-20", "to": "2026-11-02"},
    {"id": "Aqua", "label": "Aqua", "sensor": "MODIS", "pixel": "1 km", "from": "2002-07-04", "to": None},
    {"id": "Terra", "label": "Terra", "sensor": "MODIS", "pixel": "1 km", "from": "2000-11-01", "to": "2026-12-01"},
]
SAT_ORDER = [s["id"] for s in SAT_INFO]
ARRAYS = ("lat", "lon", "f", "t", "s", "flags", "frp", "scan", "track")


class BadRequest(ValueError):
    pass


def pack(head: dict, arrays: dict) -> bytes:
    """uint32 header length, JSON header, then the arrays' bytes (little-endian).
    The header's "arrays" lists name, dtype and length in order."""
    head = dict(head)
    blobs, head["arrays"] = [], []
    for name in ARRAYS:
        if name in arrays:
            a = np.ascontiguousarray(arrays[name])
            head["arrays"].append({"name": name, "dtype": a.dtype.name, "length": int(a.size)})
            blobs.append(a.astype(a.dtype.newbyteorder("<"), copy=False).tobytes())
    h = json.dumps(head).encode()
    h += b" " * (-(4 + len(h)) % 4)             # keep the arrays 4-byte aligned for the page
    return struct.pack("<I", len(h)) + h + b"".join(blobs)


def example() -> dict | None:
    """The bundled example area: {name, note, start, end, points}."""
    try:
        return json.loads(store.EXAMPLE.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def meta() -> dict:
    return {"example": example(),
            "version": __version__, "data_dir": str(config.data_dir()),
            "today": dt.datetime.now(dt.timezone.utc).date().isoformat(),
            "first_day": "2000-11-01", "satellites": SAT_INFO, "sources": sources.catalog(),
            "max_points": MAX_POINTS}


def saved_areas(body: dict | None = None, remove: bool = False) -> dict:
    try:
        if body is None:
            items = areas.load()
        elif remove:
            items = areas.delete(body.get("name"))
        else:
            items = areas.save(body.get("name"), body.get("points"))
    except ValueError as e:
        raise BadRequest(str(e)) from None
    return {"areas": items}


def _request(body: dict) -> tuple[Area, pd.Timestamp, pd.Timestamp]:
    try:
        area = Area.from_geojson(body["geometry"])
        start, end = pd.Timestamp(body["start"]).normalize(), pd.Timestamp(body["end"]).normalize()
    except AreaError as e:
        raise BadRequest(str(e)) from None
    except (KeyError, TypeError, ValueError):
        raise BadRequest("The request needs a polygon, a start date and an end date.") from None
    if pd.isna(start) or pd.isna(end) or end < start:
        raise BadRequest("The start date must be on or before the end date.")
    if start.year < store.FIRST_YEAR:
        raise BadRequest("The record starts in November 2000.")
    return area, start, end


def plan(body: dict) -> dict:
    area, start, end = _request(body)
    units = store.plan(area, start, end)
    est = jobs.estimate(units)
    est.update(km2=round(area.km2), tiles=len(area.tiles()),
               too_big=est["to_fetch"] > MAX_UNITS)
    return est


def fetch(body: dict) -> dict:
    area, start, end = _request(body)
    units = store.plan(area, start, end)
    if sum(u.needed for u in units) > MAX_UNITS:
        raise BadRequest("That is too much to download in one go. Draw a smaller area or pick fewer years.")
    return jobs.start(units)


def points(body: dict) -> bytes:
    area, start, end = _request(body)
    sats = [s for s in SAT_ORDER if s in set(body.get("satellites") or [])]
    days = (end - start).days + 1
    if days > 60000:
        raise BadRequest("The date range is too long.")
    if body.get("example") is True:          # the bundled example: nothing is downloaded or held
        return _pack_points(store.example(area, start, end, satellites=sats), start, days, sats, {"no_data": []})
    df = store.detections(area, start, end, satellites=sats, min_conf="l")
    head = {"no_data": [], "data_to": None}
    cov = store.coverage(area)
    last = start + pd.Timedelta(days=days - 1)
    spans = [cov["gap"]] if cov["gap"] else []
    if cov["to"] is not None:
        head["data_to"] = cov["to"].isoformat(timespec="minutes")
        spans.append((cov["to"].normalize() + pd.Timedelta(days=1), last))
    for a, b in spans:                       # days with nothing downloaded, as day numbers
        a, b = max(a, start), min(b, last)
        if a <= b:
            head["no_data"].append([(a - start).days, (b - start).days])
    return _pack_points(df, start, days, sats, head)


def cloud(body: dict) -> dict:
    """Share of the area under cloud around the day and night passes, one value per day
    (None where unknown). Downloads what is missing first, which can take a while."""
    area, start, end = _request(body)
    try:
        df = cloud_source.daily(area, start, end)
    except cloud_source.CloudError as e:
        raise BadRequest(str(e)) from None

    def column(name):
        return [None if pd.isna(v) else round(float(v), 3) for v in df[name]]
    return {"start": start.date().isoformat(), "days": len(df), "cells": int(df["cells"].iloc[0]) if len(df) else 0,
            "day": column("cloud_day"), "night": column("cloud_night")}


def compare(body: dict) -> dict:
    area, start, end = _request(body)
    sats = [s for s in SAT_ORDER if s in set(body.get("satellites") or [])]
    h = body.get("hex")
    try:
        hexagon = (float(h["lat"]), float(h["lon"]), float(h["km"]))
    except (TypeError, KeyError, ValueError):
        raise BadRequest("hex must be {lat, lon, km}") from None
    if not all(np.isfinite(hexagon)):
        raise BadRequest("hex must be {lat, lon, km}")
    try:
        df = store.example(area, start, end, satellites=sats, min_conf="n") if body.get("example") is True else None
        held = cloud_source.daily(area, start, end, download=False)      # only what is already on disk
        return analysis.compare(area, hexagon, start, end, satellites=sats, df=df,
                                cloud=held if len(held) and held["cells"].iloc[0] else None,
                                land=land_source.within(area))
    except AreaError as e:
        raise BadRequest(str(e)) from None


def last24() -> bytes:
    """The world's detections of the last 24 hours, from NASA's keyless file."""
    try:
        path = recent.world("24h")
    except recent.RecentError as e:
        raise BadRequest(f"The last 24 hours could not be downloaded. {e}") from None
    df = store.with_local_day(pd.read_parquet(path))
    start = df["day"].min() if len(df) else pd.Timestamp(dt.datetime.now(dt.timezone.utc).date())
    days = int((df["day"].max() - start).days) + 1 if len(df) else 1
    return _pack_points(df, start, days, SAT_ORDER, {"fetched": store.read_meta(path).get("fetched")})


def _pack_points(df: pd.DataFrame, start: pd.Timestamp, days: int, sats: list[str], head: dict) -> bytes:
    head = dict(head, start=start.date().isoformat(), days=days, satellites=sats, total=int(len(df)))
    if len(df) > MAX_POINTS:
        head.update(mode="too_big")
        return pack(head, {})
    f = (df["day"] - start).dt.days.to_numpy().astype("uint16")
    order = np.argsort(f, kind="stable")
    df, f = df.iloc[order], f[order]
    sat_idx = df["satellite"].map({s: i for i, s in enumerate(sats)}).to_numpy().astype("uint8")
    conf = df["conf"].map({"l": 0, "n": 1, "h": 2}).fillna(1).to_numpy().astype("uint8")
    flags = (df["night"].to_numpy().astype("uint8") | (conf << 1)
             | ((df["processing"] == "NRT").to_numpy().astype("uint8") << 3))
    minutes = ((df["acq_time"] - start) / pd.Timedelta(minutes=1)).to_numpy()
    # the chart counts nominal and high confidence only; low confidence stays on the map
    solid = conf > 0
    daily = {s: np.bincount(f[(sat_idx == i) & solid], minlength=days).tolist() for i, s in enumerate(sats)}
    head.update(mode="points" if len(df) else "empty", daily=daily,
                low_confidence=int((~solid).sum()), provisional=int((flags >> 3 & 1).sum()))
    return pack(head, {
        "lat": df["lat"].to_numpy("float32"), "lon": df["lon"].to_numpy("float32"), "f": f,
        "t": np.round(minutes).astype("int32"), "s": sat_idx, "flags": flags,
        "frp": df["frp"].fillna(0).to_numpy("float32"),
        "scan": df["scan"].fillna(0).to_numpy("float32"), "track": df["track"].fillna(0).to_numpy("float32")})


class Handler(BaseHTTPRequestHandler):
    server_version = "hotspots"

    def log_message(self, fmt, *args):          # keep the console to errors
        if args and str(args[1])[:1] in "45":
            super().log_message(fmt, *args)

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, allow_nan=False, default=str).encode(), "application/json")

    def _local(self) -> bool:
        """True when the request was addressed to this server by its local name."""
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _same_origin(self) -> bool:
        port = self.server.server_address[1]
        origin = self.headers.get("Origin")
        return origin in (None, f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def _guard(self, work) -> None:
        try:
            work()
        except BadRequest as e:
            self._json({"error": str(e)}, 400)
        except (BrokenPipeError, ConnectionError):
            pass
        except Exception as e:                   # show the cause in the page instead of hanging
            traceback.print_exc()
            self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_GET(self):
        if not self._local():
            return self._json({"error": "forbidden"}, 403)
        path = urlparse(self.path).path

        def work():
            if path == "/api/meta":
                self._json(meta())
            elif path == "/api/job":
                self._json(jobs.status())
            elif path == "/api/areas":
                self._json(saved_areas())
            elif path == "/api/last24":
                self._send(200, last24(), "application/octet-stream")
            elif path.startswith("/api/"):
                self._json({"error": "no such endpoint"}, 404)
            else:
                self._static(path)
        self._guard(work)

    def do_POST(self):
        if not self._local() or not self._same_origin():
            return self._json({"error": "forbidden"}, 403)
        path = urlparse(self.path).path

        def work():
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                raise BadRequest("Send JSON.")
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                raise BadRequest("The request is empty or too large.")
            try:
                body = json.loads(self.rfile.read(n))
            except ValueError:
                raise BadRequest("The request is not valid JSON.") from None
            if not isinstance(body, dict):
                raise BadRequest("The request must be a JSON object.")
            if path == "/api/plan":
                self._json(plan(body))
            elif path == "/api/fetch":
                self._json(fetch(body))
            elif path == "/api/cancel":
                self._json(jobs.cancel())
            elif path == "/api/areas":
                self._json(saved_areas(body))
            elif path == "/api/areas/delete":
                self._json(saved_areas(body, remove=True))
            elif path == "/api/cloud":
                self._json(cloud(body))
            elif path == "/api/compare":
                self._json(compare(body))
            elif path == "/api/points":
                self._send(200, points(body), "application/octet-stream")
            else:
                self._json({"error": "no such endpoint"}, 404)
        self._guard(work)

    def _static(self, path: str) -> None:
        rel = path.lstrip("/") or "index.html"
        f = (STATIC / rel).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file():
            self._json({"error": "not found"}, 404)
            return
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if f.suffix == ".js":
            ctype = "text/javascript"
        self._send(200, f.read_bytes(), ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))


def make_server(port: int = config.PORT) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(port: int = config.PORT, open_browser: bool = True) -> None:
    url = f"http://127.0.0.1:{port}"
    try:
        httpd = make_server(port)
    except OSError:
        print(f"Port {port} is in use: hotspot-explorer is probably already running at {url}", flush=True)
        if open_browser:
            import webbrowser
            webbrowser.open(url)
        return
    print(f"hotspot-explorer at {url}   data folder: {config.data_dir()}   (Ctrl+C to stop)", flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
