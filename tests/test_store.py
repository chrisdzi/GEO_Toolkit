"""Store, areas and server rules, on synthetic data: no network, no archive needed."""
from __future__ import annotations

import datetime as dt
import http.client
import json
import struct
import threading

import numpy as np
import pandas as pd
import pytest

from hotspots import config, jobs, server, store
from hotspots.regions import Area, AreaError, tile_bounds, tile_name
from hotspots.sources import mirror


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("FIRMS_MAP_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    config.set_data_dir(tmp_path / "data")
    yield tmp_path / "data"
    config.set_data_dir(None)


def rows(n=0, **over) -> pd.DataFrame:
    base = {"lat": 47.5, "lon": 37.5, "acq_time": pd.Timestamp("2024-06-01 10:30"), "satellite": "N20",
            "night": False, "frp": 5.0, "conf": "n", "type": 0, "processing": "SP",
            "ti4": 330.0, "ti5": 290.0, "scan": 0.4, "track": 0.4}
    df = pd.DataFrame([base] * n) if n else pd.DataFrame(columns=list(base))
    for k, v in over.items():
        df[k] = v
    return df


BOX = Area.from_bbox(37, 47, 38, 48)


# ---- areas ----
def test_tiles_and_names():
    assert tile_name(45, 35) == "N45E035" and tile_name(-5, -60) == "S05W060"
    assert tile_bounds("S05W060") == (-60, -5, -55, 0)
    assert BOX.tiles() == ["N45E035"]
    assert Area.from_bbox(34, 44, 41, 51).tiles() == ["N40E030", "N40E035", "N40E040",
                                                      "N45E030", "N45E035", "N45E040",
                                                      "N50E030", "N50E035", "N50E040"]


def test_area_size_and_contains():
    one_degree = Area.from_bbox(0, 0, 1, 1)
    assert one_degree.km2 == pytest.approx(12364, rel=0.01)
    tri = Area.from_geojson({"type": "Polygon", "coordinates": [[[0, 0], [2, 0], [0, 2], [0, 0]]]})
    assert tri.contains([0.5, 1.9], [0.5, 1.9]).tolist() == [True, False]


def test_date_line_and_bad_shapes_are_refused():
    with pytest.raises(AreaError, match="date line"):
        Area.from_geojson({"type": "Polygon", "coordinates": [[[170, 0], [190, 0], [190, 5], [170, 0]]]})
    with pytest.raises(AreaError):
        Area.from_geojson({"type": "Point", "coordinates": [0, 0]})


# ---- tiles on disk ----
def test_empty_tile_counts_as_held():
    p = store.tile_path("mirror", 2020, "N45E035")
    assert store.write_tile(rows(0), p, source="mirror") == 0
    units = store.plan(BOX, "2020-03-01", "2020-03-31")
    assert [(u.year, u.held, u.needed) for u in units] == [(2020, True, False)]
    assert store.detections(BOX, "2020-03-01", "2020-03-31").empty


def test_plan_pads_a_day_into_the_next_year():
    units = store.plan(BOX, "2021-01-01", "2021-12-31", now=dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc))
    assert [u.year for u in units] == [2020, 2021, 2022] and all(u.needed for u in units)


def test_current_year_and_provisional_tiles_go_stale():
    now = dt.datetime.now(dt.timezone.utc)
    p = store.tile_path("mirror", now.year, "N45E035")
    store.write_tile(rows(1), p)
    assert not store.is_stale(p, now.year)
    assert store.is_stale(p, now.year, now + dt.timedelta(hours=13))
    old = store.tile_path("mirror", 2023, "N45E035")
    store.write_tile(rows(2, processing=["SP", "NRT"]), old)
    assert not store.is_stale(old, 2023, now + dt.timedelta(days=5))
    assert store.is_stale(old, 2023, now + dt.timedelta(days=31))
    final = store.tile_path("mirror", 2022, "N45E035")
    store.write_tile(rows(1), final)
    assert not store.is_stale(final, 2022, now + dt.timedelta(days=4000))


def test_final_data_replaces_provisional_per_satellite():
    t = pd.to_datetime(["2024-06-01 10:00", "2024-06-01 10:00", "2024-06-03 10:00", "2024-06-01 10:00"])
    df = rows(4, acq_time=t, processing=["SP", "NRT", "NRT", "NRT"], satellite=["N20", "N20", "N20", "N21"])
    store.write_tile(df, store.tile_path("mirror", 2024, "N45E035"))
    out = store.detections(BOX, "2024-06-01", "2024-06-30")
    got = sorted(zip(out["satellite"], out["processing"], out["day"].dt.day))
    assert got == [("N20", "NRT", 3), ("N20", "SP", 1), ("N21", "NRT", 1)]


def test_day_is_the_local_day_not_the_utc_day():
    # 23:30 UTC at 37.5 E is 02:00 next morning there; 150 W would be the same local day
    df = rows(1, acq_time=pd.Timestamp("2024-06-01 23:30"))
    store.write_tile(df, store.tile_path("mirror", 2024, "N45E035"))
    assert store.detections(BOX, "2024-06-01", "2024-06-01").empty
    out = store.detections(BOX, "2024-06-02", "2024-06-02")
    assert len(out) == 1 and out["solar_time"].iloc[0] == pd.Timestamp("2024-06-02 02:00")


def test_polygon_satellite_and_confidence_filters():
    df = rows(4, lat=[47.2, 47.8, 47.2, 47.2], lon=[37.2, 37.8, 37.2, 37.2],
              satellite=["N20", "N20", "Aqua", "N20"], conf=["n", "n", "n", "l"])
    store.write_tile(df, store.tile_path("mirror", 2024, "N45E035"))
    tri = Area.from_geojson({"type": "Polygon", "coordinates": [[[37, 47], [38, 47], [37, 48], [37, 47]]]})
    assert len(store.detections(tri, "2024-06-01", "2024-06-01")) == 2            # VIIRS, low kept
    assert len(store.detections(tri, "2024-06-01", "2024-06-01", min_conf="n")) == 1
    assert len(store.detections(tri, "2024-06-01", "2024-06-01", satellites=store.SATELLITES)) == 3


def test_write_is_atomic_and_checks_columns(data_dir):
    p = store.tile_path("mirror", 2024, "N45E035")
    with pytest.raises(ValueError, match="missing columns"):
        store.write_tile(rows(1).drop(columns=["frp"]), p)
    assert not p.exists() and not p.with_suffix(".part").exists()
    store.write_tile(rows(3), p)
    assert store.read_meta(p)["schema_version"] == "1" and not p.with_suffix(".part").exists()


# ---- download job ----
def test_job_fetches_only_what_is_needed_and_resumes(monkeypatch):
    calls = []

    def fake(year, tile, dest):
        calls.append(year)
        if year == 2021 and calls.count(2021) == 1:
            raise mirror.MirrorError("network down")
        return store.write_tile(rows(2), dest)

    monkeypatch.setattr(mirror, "fetch", fake)
    now = dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc)
    jobs.start(store.plan(BOX, "2020-06-01", "2022-06-01", now=now))
    st = jobs.wait(10)
    assert st["state"] == "done" and len(st["errors"]) == 1 and sorted(calls) == [2020, 2021, 2022]
    jobs.start(store.plan(BOX, "2020-06-01", "2022-06-01", now=now))      # only the failed year again
    assert jobs.wait(10)["errors"] == [] and calls.count(2021) == 2 and len(calls) == 4
    st = jobs.start(store.plan(BOX, "2020-06-01", "2022-06-01", now=now))  # nothing left
    assert st["total"] == 0 and len(calls) == 4


def test_mirror_refuses_a_changed_layout():
    import duckdb
    con = duckdb.connect()
    f = (config.data_dir().parent / "odd.parquet").as_posix()
    con.execute(f"COPY (SELECT 1 AS lat, 2 AS lon) TO '{f}' (FORMAT parquet)")
    with pytest.raises(mirror.MirrorError, match="layout has changed"):
        mirror._check(con, f)


# ---- server ----
@pytest.fixture
def http():
    httpd = server.make_server(0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]

    def call(method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        h = {"Host": f"127.0.0.1:{port}"}
        if body is not None:
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        c.request(method, path, None if body is None else json.dumps(body), h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data
    import http.client
    yield call
    httpd.shutdown()
    httpd.server_close()


GEO = {"type": "Polygon", "coordinates": [[[37, 47], [38, 47], [38, 48], [37, 48], [37, 47]]]}


def test_other_hosts_and_other_pages_are_refused(http):
    assert http("GET", "/api/meta")[0] == 200
    assert http("GET", "/api/meta", headers={"Host": "evil.example"})[0] == 403
    body = {"geometry": GEO, "start": "2024-06-01", "end": "2024-06-02"}
    assert http("POST", "/api/plan", body)[0] == 200
    assert http("POST", "/api/plan", body, {"Origin": "https://evil.example"})[0] == 403
    assert http("POST", "/api/plan", body, {"Content-Type": "text/plain"})[0] == 400
    assert http("GET", "/../pyproject.toml")[0] == 404


def test_the_key_never_reaches_the_page(http, monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "s3cr3tkeys3cr3tkeys3cr3tkey12345")
    status, data = http("GET", "/api/meta")
    assert status == 200 and b"s3cr3t" not in data
    assert any(s["id"] == "firms_key" and s["status"] == "connected" for s in json.loads(data)["sources"])


def test_points_are_packed_by_day(http):
    t = pd.to_datetime(["2024-06-02 10:00", "2024-06-01 10:00", "2024-06-02 22:00"])
    df = rows(3, acq_time=t, satellite=["N21", "N20", "N20"], night=[False, False, True], conf=["h", "n", "l"])
    store.write_tile(df, store.tile_path("mirror", 2024, "N45E035"))
    status, buf = http("POST", "/api/points", {"geometry": GEO, "start": "2024-06-01", "end": "2024-06-03",
                                                "satellites": ["N20", "N21"]})
    assert status == 200
    n = struct.unpack_from("<I", buf)[0]
    head = json.loads(buf[4:4 + n])
    assert head["mode"] == "points" and head["total"] == 3 and head["days"] == 3
    assert head["daily"] == {"N20": [1, 0, 0], "N21": [0, 1, 0]} and head["low_confidence"] == 1
    off = 4 + n
    arr = {}
    for a in head["arrays"]:
        arr[a["name"]] = np.frombuffer(buf, dtype=a["dtype"], count=a["length"], offset=off)
        off += a["length"] * np.dtype(a["dtype"]).itemsize
    assert arr["f"].tolist() == [0, 1, 2]                    # the 22:00 UTC pass is 00:30 local on day 3
    assert arr["flags"].tolist() == [1 << 1, 2 << 1, 1]      # conf n, conf h, night + conf l
    assert off == len(buf)
