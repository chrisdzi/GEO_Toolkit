"""Cloud at pass times and the sub-area comparison, on made-up data. No network."""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pandas as pd
import pytest

from hotspots import analysis, store
from hotspots.regions import Area, AreaError
from hotspots.sources import cloud
from test_store import data_dir, http  # noqa: F401  (fixtures)

UTC = dt.timezone.utc
AREA = Area.from_bbox(20, 10, 22, 12)                    # about 220 km across
SUB = Area.from_bbox(21.0, 11.0, 21.1, 11.1)             # about 11 km across
GEO = {"type": "Polygon", "coordinates": [[[20, 10], [22, 10], [22, 12], [20, 12], [20, 10]]]}
SUB_GEO = {"type": "Polygon", "coordinates": [[[21, 11], [21.1, 11], [21.1, 11.1], [21, 11.1], [21, 11]]]}


# ---------------------------------------------------------------- cloud
def test_cloud_is_read_at_the_local_pass_hours():
    hours = pd.date_range("2024-03-01", periods=72, freq="h")
    cover = np.zeros(72)
    # at 30 E local solar time is UTC + 2 h: 13:00-14:59 local on 2 March is 11:00-12:59 UTC
    cover[24 + 11] = 100
    cover[24 + 12] = 50
    cover[24 + 23] = 80        # 01:00 local on 3 March
    d = cloud.to_daily(hours.strftime("%Y-%m-%dT%H:%M"), cover, lon=30.0).set_index("day")
    assert d.loc["2024-03-02", "cloud_day"] == pytest.approx(0.75)
    assert d.loc["2024-03-02", "cloud_night"] == 0
    assert d.loc["2024-03-03", "cloud_night"] == pytest.approx(0.4)      # 01:00 = 80%, 02:00 = 0%


def test_sample_points_sit_on_a_shared_grid_and_are_capped():
    assert cloud.cells(Area.from_bbox(27.80, 36.05, 27.85, 36.10)) == [(36.125, 27.875)]
    many = cloud.cells(Area.from_bbox(20, 10, 25, 15))
    assert len(many) == cloud.MAX_CELLS and len(set(many)) == cloud.MAX_CELLS
    assert cloud.cell_name(-5.125, 28.375) == "S05.12E028.38" or cloud.cell_name(-5.125, 28.375) == "S05.13E028.38"


@pytest.fixture
def meteo(monkeypatch):
    """Stand-in for Open-Meteo: 40% cloud everywhere, 90% on 2 March 2024."""
    asked = []

    def fake(points, first, last):
        asked.append((len(points), first, last))
        t = pd.date_range(first, pd.Timestamp(last) + pd.Timedelta(hours=23), freq="h")
        v = np.where(t.normalize() == pd.Timestamp("2024-03-02"), 90, 40)
        return [{"hourly": {"time": list(t.strftime("%Y-%m-%dT%H:%M")), "cloud_cover": v.tolist()}} for _ in points]
    monkeypatch.setattr(cloud, "_download", fake)
    return asked


def test_cloud_is_downloaded_once_and_averaged_over_the_area(meteo):
    now = dt.datetime(2026, 6, 1, tzinfo=UTC)
    box = Area.from_bbox(0.05, 0.05, 0.45, 0.2)          # two grid squares, near longitude 0
    d = cloud.daily(box, "2024-03-01", "2024-03-03", now=now)
    assert d["cells"].tolist() == [2, 2, 2] and len(meteo) == 1 and meteo[0][0] == 2
    assert d["cloud_day"].tolist() == pytest.approx([0.4, 0.9, 0.4])
    cloud.daily(box, "2024-01-01", "2024-12-31", now=now)
    assert len(meteo) == 1                               # the year is held: nothing asked again
    cloud.daily(box, "2025-01-01", "2025-01-02", now=now)
    assert len(meteo) == 2


def test_cloud_endpoint_gives_one_value_per_day(http, meteo):  # noqa: F811
    status, data = http("POST", "/api/cloud", {"geometry": GEO, "start": "2024-03-01", "end": "2024-03-03"})
    r = json.loads(data)
    assert status == 200 and r["days"] == 3 and r["cells"] >= 1 and r["day"][1] == pytest.approx(0.9, abs=0.01)


def test_cloud_service_errors_reach_the_page_as_a_message(http, monkeypatch):  # noqa: F811
    def down(points, first, last):
        raise cloud.CloudError("Could not reach the cloud service (Open-Meteo): ConnectionError")
    monkeypatch.setattr(cloud, "_download", down)
    status, data = http("POST", "/api/cloud", {"geometry": GEO, "start": "2024-03-01", "end": "2024-03-03"})
    assert status == 400 and b"Open-Meteo" in data


# ---------------------------------------------------------------- sub-area
def detections(parts) -> pd.DataFrame:
    df = pd.concat(parts, ignore_index=True)
    df["conf"] = "n"
    return df


def background(rng, start, end, per_day=40, season=None) -> pd.DataFrame:
    """Fires spread evenly over AREA (optionally only in some calendar months)."""
    days = pd.date_range(start, end, freq="D")
    if season:
        days = days[days.month.isin(season)]
    day = np.repeat(days, per_day)
    return pd.DataFrame({"lon": rng.uniform(20, 22, len(day)), "lat": rng.uniform(10, 12, len(day)), "day": day})


def at_sub(days) -> pd.DataFrame:
    days = pd.DatetimeIndex(days)
    return pd.DataFrame({"lon": 21.05, "lat": 11.05, "day": days})


def test_a_fixed_source_reads_as_persistent():
    rng = np.random.default_rng(1)
    days = pd.date_range("2021-01-01", "2023-12-31", freq="3D")           # seen every third day, all year
    r = analysis.compare(AREA, SUB, "2021-01-01", "2023-12-31",
                         df=detections([background(rng, "2021-01-01", "2023-12-31", 10), at_sub(days)]))
    assert r["verdict"] == "persistent" and r["outlier_periods"] >= 30 and r["n_periods"] == 36
    assert r["patches"] > 100 and r["rank_active_days"] > 0.99 and "of 36 months" in r["detail"]


def test_an_injected_burst_reads_as_an_event():
    rng = np.random.default_rng(2)
    burst = pd.date_range("2022-08-05", "2022-08-20", freq="D")
    r = analysis.compare(AREA, SUB, "2021-01-01", "2023-12-31",
                         df=detections([background(rng, "2021-01-01", "2023-12-31", 10), at_sub(burst)]))
    assert r["verdict"] == "event" and r["outlier_periods"] == 1
    assert "1 Aug 2022" in r["detail"] and "31 Aug 2022" in r["detail"]


def test_uniform_seasonal_burning_does_not_make_the_sub_area_stand_out():
    rng = np.random.default_rng(3)
    df = detections([background(rng, "2020-01-01", "2023-12-31", 400, season=[2, 3])])   # everything burns in Feb-Mar
    r = analysis.compare(AREA, SUB, "2020-01-01", "2023-12-31", df=df)
    assert r["verdict"] == "none" and r["outlier_periods"] == 0
    assert 0.05 < r["rank_active_days"] < 0.95


def test_a_place_that_flares_every_summer_reads_as_seasonal():
    rng = np.random.default_rng(4)
    summers = [d for y in (2020, 2021, 2022, 2023) for d in pd.date_range(f"{y}-07-01", f"{y}-08-31", freq="2D")]
    r = analysis.compare(AREA, SUB, "2020-01-01", "2023-12-31",
                         df=detections([background(rng, "2020-01-01", "2023-12-31", 10), at_sub(summers)]))
    assert r["verdict"] == "seasonal" and "4 of the 4 years" in r["detail"]


def test_short_ranges_small_areas_and_stray_sub_areas_are_handled():
    rng = np.random.default_rng(5)
    df = detections([background(rng, "2023-07-01", "2023-07-20", 10), at_sub(pd.date_range("2023-07-05", "2023-07-15"))])
    r = analysis.compare(AREA, SUB, "2023-07-01", "2023-07-20", df=df)
    assert r["verdict"] == "too_short" and r["period"] == "week" and "six months" in r["detail"]
    assert len(r["daily"]) == 20 and sum(r["daily"]) == 11
    big = analysis.compare(AREA, Area.from_bbox(20.2, 10.2, 21.6, 11.6), "2023-07-01", "2023-07-20", df=df)
    assert big["verdict"] == "not_enough" and big["patches"] < analysis.MIN_PATCHES
    empty = analysis.compare(AREA, Area.from_bbox(20.5, 10.5, 20.6, 10.6), "2021-01-01", "2023-12-31",
                             df=detections([at_sub(["2022-01-01"])]))
    assert empty["verdict"] == "not_enough" and empty["detections"] == 0
    with pytest.raises(AreaError, match="inside the area"):
        analysis.compare(AREA, Area.from_bbox(30, 30, 30.1, 30.1), "2023-07-01", "2023-07-20", df=df)


def test_compare_endpoint_reads_the_store(http):  # noqa: F811
    t = pd.date_range("2024-01-01 12:00", "2024-12-30 12:00", freq="2D")
    rng = np.random.default_rng(6)
    n = 4000
    rows = pd.DataFrame({
        "lat": np.r_[np.full(len(t), 11.05), rng.uniform(10, 12, n)], "lon": np.r_[np.full(len(t), 21.05), rng.uniform(20, 22, n)],
        "acq_time": np.r_[t.to_numpy(), rng.choice(pd.date_range("2024-01-01 12:00", "2024-12-30 12:00", freq="D").to_numpy(), n)],
        "satellite": "N20", "night": False, "frp": 5.0, "conf": "n", "type": 0, "processing": "SP",
        "ti4": 330.0, "ti5": 290.0, "scan": 0.4, "track": 0.4})
    for tile in AREA.tiles():
        w, s, e, nn = __import__("hotspots.regions", fromlist=["tile_bounds"]).tile_bounds(tile)
        part = rows[(rows.lon >= w) & (rows.lon < e) & (rows.lat >= s) & (rows.lat < nn)]
        store.write_tile(part, store.tile_path("mirror", 2024, tile))
    body = {"geometry": GEO, "sub": SUB_GEO, "start": "2024-01-01", "end": "2024-12-30", "satellites": ["N20"]}
    status, data = http("POST", "/api/compare", body)
    r = json.loads(data)
    assert status == 200 and r["verdict"] == "persistent" and r["n_periods"] == 12 and len(r["periods"]) == 12
    assert http("POST", "/api/compare", dict(body, sub=None))[0] == 400
