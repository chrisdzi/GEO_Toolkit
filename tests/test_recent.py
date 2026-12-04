"""Newest days, last 24 hours, saved areas and the Stop button. No network: NASA is faked."""
from __future__ import annotations

import datetime as dt
import json
import struct
import threading

import pandas as pd
import pytest
import requests

from hotspots import jobs, server, store
from hotspots.sources import mirror, recent
from test_store import BOX, GEO, data_dir, http, rows  # noqa: F401  (fixtures)

UTC = dt.timezone.utc
VIIRS_CSV = pd.DataFrame({
    "latitude": [47.5, 47.6, 10.0], "longitude": [37.5, 37.6, 10.0], "bright_ti4": [330.0, 340.0, 350.0],
    "scan": [0.4, 0.4, 0.5], "track": [0.4, 0.4, 0.5], "acq_date": ["2026-06-01", "2026-06-02", "2026-06-02"],
    "acq_time": ["0010", "1030", "5"], "satellite": ["N20", "N20", "N20"],
    "confidence": ["nominal", "high", "low"], "version": ["2.0NRT"] * 3, "bright_ti5": [290.0, 291.0, 292.0],
    "frp": [5.0, 6.0, 7.0], "daynight": ["N", "D", "N"]})
MODIS_CSV = pd.DataFrame({
    "latitude": [47.7], "longitude": [37.7], "brightness": [320.0], "scan": [1.0], "track": [1.0],
    "acq_date": ["2026-06-02"], "acq_time": ["0900"], "satellite": ["A"], "confidence": ["85"],
    "version": ["6.1NRT"], "bright_t31": [295.0], "frp": [20.0], "daynight": ["D"]})


@pytest.fixture
def nasa(monkeypatch):
    """Stand-in for NASA: records the addresses asked for, answers with the tables above."""
    asked = []

    def fake(url, stop=None, hide=None):
        asked.append(url)
        return MODIS_CSV.copy() if "MODIS" in url.upper() else VIIRS_CSV.copy()
    monkeypatch.setattr(recent, "_download", fake)
    return asked


def test_nasa_files_are_read_into_the_store_columns():
    v = recent.to_raw(VIIRS_CSV, "N21")
    assert list(v.columns) == store.RAW_COLUMNS
    assert v["conf"].tolist() == ["n", "h", "l"] and v["satellite"].unique().tolist() == ["N21"]
    assert v["acq_time"].tolist() == list(pd.to_datetime(["2026-06-01 00:10", "2026-06-02 10:30", "2026-06-02 00:05"]))
    assert v["night"].tolist() == [True, False, True] and set(v["processing"]) == {"NRT"}
    m = recent.to_raw(MODIS_CSV)
    assert m["satellite"].tolist() == ["Aqua"] and m["conf"].tolist() == ["h"] and m["ti4"].tolist() == [320.0]
    with pytest.raises(recent.RecentError):
        recent.to_raw(pd.DataFrame({"x": [1]}))


def test_newest_days_are_planned_only_for_recent_ranges():
    now = dt.datetime(2026, 6, 3, 12, tzinfo=UTC)
    old = store.plan(BOX, "2025-01-01", "2025-12-31", now=now)
    assert {u.source for u in old} == {"mirror"}
    new = store.plan(BOX, "2026-05-01", "2026-06-03", now=now)
    assert [(u.source, u.tile, u.needed) for u in new] == [("mirror", "N45E035", True), ("recent", "N45E035", True)]
    p = store.tile_path("recent", 2026, "N45E035")
    store.write_tile(rows(0), p)
    assert not store.is_stale(p, 2026, source="recent")
    assert store.is_stale(p, 2026, dt.datetime.now(UTC) + dt.timedelta(hours=4), "recent")


def test_without_a_key_the_world_file_fills_the_tail_and_the_hole_is_recorded(nasa):
    now = dt.datetime(2026, 6, 3, 12, tzinfo=UTC)
    # also in NASA's file, stamped a minute apart (NASA's deliveries of one pass can differ so)
    held = rows(1, acq_time=pd.Timestamp("2026-06-01 00:11"), processing="NRT", night=True)
    store.write_tile(held, store.tile_path("mirror", 2026, "N45E035"), covered_to="2026-05-29T10:00:00")
    dest = store.tile_path("recent", 2026, "N45E035")
    n = recent.fetch("N45E035", dest, pd.Timestamp("2026-05-29 10:00"), now=now)
    assert n == 5 and len(nasa) == 3                       # 2 in the tile for each VIIRS satellite, 1 MODIS
    meta = store.read_meta(dest)
    assert meta["route"] == "world" and meta["covers_from"] == "2026-06-01"
    recent.fetch("N45E035", dest, pd.Timestamp("2026-05-29 10:00"), now=now)
    assert len(nasa) == 3                                  # the world file is shared, not downloaded again

    df = store.detections(BOX, "2026-05-25", "2026-06-03", satellites=store.SATELLITES)
    assert len(df) == 5                                    # the detection held twice comes back once
    cov = store.coverage(BOX, now=now)
    assert cov["gap"] == (pd.Timestamp("2026-05-30"), pd.Timestamp("2026-05-31"))
    assert cov["to"] == pd.Timestamp("2026-06-03 12:00")


def test_with_a_key_only_the_tile_is_asked_for_in_five_day_steps(nasa, monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "k" * 32)
    now = dt.datetime(2026, 6, 3, 12, tzinfo=UTC)
    dest = store.tile_path("recent", 2026, "N45E035")
    recent.fetch("N45E035", dest, pd.Timestamp("2026-05-27 08:00"), now=now)
    assert len(nasa) == 6 and all("/35,45,40,50/" in u for u in nasa)          # 8 days = 2 requests x 3 sources
    assert nasa[0].endswith("/5/2026-05-27") and nasa[1].endswith("/3/2026-06-01")
    meta = store.read_meta(dest)
    assert meta["route"] == "api" and meta["covers_from"] == "2026-05-27"
    assert "k" * 32 not in json.dumps(meta)
    assert store.coverage(BOX, now=now)["gap"] is None


def test_the_key_is_not_in_error_messages(monkeypatch):
    key = "s3cr3tkeys3cr3tkeys3cr3tkey12345"

    class Reply:
        status_code = 400

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def iter_content(self, n):
            return [f"Invalid request for {key}".encode()]
    monkeypatch.setattr(requests, "get", lambda *a, **k: Reply())
    with pytest.raises(recent.RecentError) as e:
        recent._download(f"https://example.org/{key}/x", hide=key)
    assert key not in str(e.value) and "KEY" in str(e.value)

    def boom(*a, **k):
        raise requests.ConnectionError(f"could not open https://example.org/{key}/x")
    monkeypatch.setattr(requests, "get", boom)
    with pytest.raises(recent.RecentError) as e:
        recent._download(f"https://example.org/{key}/x", hide=key)
    assert key not in str(e.value)


def test_stop_ends_the_job_without_calling_it_an_error(monkeypatch):
    started = threading.Event()

    def slow(year, tile, dest):
        started.set()
        assert jobs._cancel.wait(5)
        raise mirror.MirrorError("interrupted")
    monkeypatch.setattr(mirror, "fetch", slow)
    jobs.start(store.plan(BOX, "2020-01-01", "2021-12-31"))
    assert started.wait(5)
    jobs.cancel()
    st = jobs.wait(5)
    assert st["state"] == "cancelled" and st["errors"] == []


def test_points_say_which_days_have_no_data(http):  # noqa: F811
    year = dt.datetime.now(UTC).year
    store.write_tile(rows(1, acq_time=pd.Timestamp(year, 1, 2, 10)), store.tile_path("mirror", year, "N45E035"),
                     covered_to=f"{year}-01-03T09:00:00")
    status, buf = http("POST", "/api/points", {"geometry": GEO, "start": f"{year}-01-01", "end": f"{year}-01-06",
                                                "satellites": ["N20"]})
    head = json.loads(buf[4:4 + struct.unpack_from("<I", buf)[0]])
    assert status == 200 and head["no_data"] == [[3, 5]] and head["data_to"].startswith(f"{year}-01-03")


def test_last_24_hours_come_from_the_world_file(http, monkeypatch, data_dir):  # noqa: F811
    p = data_dir / "recent" / "world_24h.parquet"
    df = rows(3, lat=[10.0, -20.0, 47.5], lon=[100.0, -60.0, 37.5], satellite=["N20", "Aqua", "N21"],
              acq_time=pd.Timestamp("2026-06-02 12:00"), processing="NRT")
    store.write_tile(df, p)
    monkeypatch.setattr(recent, "world", lambda span="24h", stop=None: p)
    status, buf = http("GET", "/api/last24")
    head = json.loads(buf[4:4 + struct.unpack_from("<I", buf)[0]])
    assert status == 200 and head["total"] == 3 and head["mode"] == "points" and head["fetched"]
    assert head["satellites"] == server.SAT_ORDER

    def down(span="24h", stop=None):
        raise recent.RecentError("Could not reach NASA: ConnectionError")
    monkeypatch.setattr(recent, "world", down)
    status, buf = http("GET", "/api/last24")
    assert status == 400 and b"could not be downloaded" in buf


def test_areas_are_saved_replaced_and_deleted(http, data_dir):  # noqa: F811
    pts = [[47, 37], [47, 38], [48, 38]]
    assert json.loads(http("GET", "/api/areas")[1]) == {"areas": []}
    status, data = http("POST", "/api/areas", {"name": "  Donbas   test ", "points": pts})
    assert status == 200 and json.loads(data)["areas"] == [{"name": "Donbas test", "points": [[47.0, 37.0], [47.0, 38.0], [48.0, 38.0]]}]
    http("POST", "/api/areas", {"name": "donbas TEST", "points": pts + [[48, 37]]})        # same name: replaced
    http("POST", "/api/areas", {"name": "Amazon", "points": pts})
    saved = json.loads(http("GET", "/api/areas")[1])["areas"]
    assert [a["name"] for a in saved] == ["Amazon", "donbas TEST"] and len(saved[1]["points"]) == 4
    assert http("POST", "/api/areas", {"name": "", "points": pts})[0] == 400
    assert http("POST", "/api/areas", {"name": "x", "points": [[0, 0], [1, 1]]})[0] == 400
    assert http("POST", "/api/areas", {"name": "x", "points": [[0, 170], [0, 190], [5, 190]]})[0] == 400
    assert http("POST", "/api/areas", {"name": "x", "points": "nonsense"})[0] == 400
    left = json.loads(http("POST", "/api/areas/delete", {"name": "Amazon"})[1])["areas"]
    assert [a["name"] for a in left] == ["donbas TEST"]
    assert json.loads((data_dir / "areas.json").read_text(encoding="utf-8"))["areas"][0]["name"] == "donbas TEST"


def test_the_bundled_example_needs_no_download(http, data_dir):  # noqa: F811
    ex = json.loads(http("GET", "/api/meta")[1])["example"]
    geo = {"type": "Polygon", "coordinates": [[[lon, lat] for lat, lon in ex["points"] + ex["points"][:1]]]}
    status, buf = http("POST", "/api/points", {"geometry": geo, "start": ex["start"], "end": ex["end"],
                                                "satellites": server.SAT_ORDER, "example": True})
    head = json.loads(buf[4:4 + struct.unpack_from("<I", buf)[0]])
    assert status == 200 and head["mode"] == "points" and head["total"] > 1000
    assert not (data_dir / "tiles").exists()                # nothing was fetched or written
