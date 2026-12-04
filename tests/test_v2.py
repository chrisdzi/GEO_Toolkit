"""Cloud at pass times and the hexagon comparison, on made-up data. No network."""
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
GEO = {"type": "Polygon", "coordinates": [[[20, 10], [22, 10], [22, 12], [20, 12], [20, 10]]]}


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


# ---------------------------------------------------------------- one hexagon against the rest
HEX = (11.05, 21.05, 6.0)                                 # lat, lon, radius in km: about 94 km2


def detections(parts) -> pd.DataFrame:
    df = pd.concat(parts, ignore_index=True)
    df["conf"] = "n"
    return df


def background(rng, start, end, per_day=40, season=None, box=(20, 10, 22, 12)) -> pd.DataFrame:
    """Fires spread evenly over a box (optionally only in some calendar months)."""
    days = pd.date_range(start, end, freq="D")
    if season:
        days = days[days.month.isin(season)]
    day = np.repeat(days, per_day)
    w, s, e, n = box
    return pd.DataFrame({"lon": rng.uniform(w, e, len(day)), "lat": rng.uniform(s, n, len(day)), "day": day})


def at_hex(days) -> pd.DataFrame:
    days = pd.DatetimeIndex(days)
    return pd.DataFrame({"lon": HEX[1], "lat": HEX[0], "day": days})


def test_hexagons_are_equal_in_area_and_cover_every_point():
    grid = analysis.Grid(48.0, 37.0, 5.0)
    rng = np.random.default_rng(0)
    lon, lat = rng.uniform(35, 39, 5000), rng.uniform(46, 50, 5000)
    q, r = grid.cell(lon, lat)
    x, y = grid.project(lon, lat)
    cx, cy = grid.centre(q, r)
    assert np.hypot(x - cx, y - cy).max() <= 5.0 + 1e-9             # every point is inside its hexagon
    assert grid.cell([37.0], [48.0]) == (0, 0)
    for q1, r1 in [(0, 0), (30, -40)]:                                # far from the centre the area is the same
        ring = [[lon_, lat_] for lat_, lon_ in grid.outline(q1, r1)]
        km2 = Area.from_geojson({"type": "Polygon", "coordinates": [ring + [ring[0]]]}).km2
        assert km2 == pytest.approx(grid.km2, rel=0.01)


def test_a_fixed_source_reads_as_persistent_everywhere():
    rng = np.random.default_rng(1)
    days = pd.date_range("2021-01-01", "2023-12-31", freq="3D")           # seen every third day, all year
    r = analysis.compare(AREA, HEX, "2021-01-01", "2023-12-31",
                         df=detections([background(rng, "2021-01-01", "2023-12-31", 10), at_hex(days)]))
    assert r["verdict"] == "persistent" and r["outlier_periods"] >= 30 and r["n_periods"] == 36
    assert r["patches"] > 100 and r["rank_active_days"] > 0.99 and "of 36 months" in r["detail"]
    assert r["around"]["verdict"] == "persistent" and r["near_hexagons"] == 18 and len(r["near"]) == 18
    assert "every season" in r["around"]["detail"]
    assert r["season"]["verdict"] == "flat" and len(r["outline"]) == 6


def test_an_injected_burst_reads_as_an_event_and_not_as_a_season():
    rng = np.random.default_rng(2)
    burst = pd.date_range("2022-08-05", "2022-08-20", freq="D")
    r = analysis.compare(AREA, HEX, "2021-01-01", "2023-12-31",
                         df=detections([background(rng, "2021-01-01", "2023-12-31", 10), at_hex(burst)]))
    assert r["verdict"] == "event" and r["outlier_periods"] == 1
    assert "1 Aug 2022" in r["detail"] and "31 Aug 2022" in r["detail"]
    assert r["around"]["verdict"] == "event"
    assert r["season"]["verdict"] == "once" and "Aug 2022" in r["season"]["detail"]
    august = next(p for p in r["periods"] if p["start"] == "2022-08-01")
    assert august["unusual"] and august["stands_near"] and august["usual"] <= 1


def test_uniform_seasonal_burning_does_not_make_the_hexagon_stand_out():
    rng = np.random.default_rng(3)
    df = detections([background(rng, "2020-01-01", "2023-12-31", 400, season=[2, 3])])   # everything burns in Feb-Mar
    r = analysis.compare(AREA, HEX, "2020-01-01", "2023-12-31", df=df)
    assert r["verdict"] == "none" and r["outlier_periods"] == 0 and r["around"]["verdict"] == "none"
    assert 0.05 < r["rank_active_days"] < 0.95
    s = r["season"]
    assert s["verdict"] == "seasonal" and "Feb" in s["months"] and "same time" in s["detail"]


def test_a_hexagon_in_a_burning_region_stands_out_in_the_area_but_not_from_its_surroundings():
    rng = np.random.default_rng(7)
    region = (20.5, 10.5, 21.6, 11.6)                     # about 120 km across, around the hexagon; burns Jul-Aug
    df = detections([background(rng, "2020-01-01", "2023-12-31", 5),
                     background(rng, "2020-01-01", "2023-12-31", 300, season=[7, 8], box=region)])
    r = analysis.compare(AREA, HEX, "2020-01-01", "2023-12-31", df=df)
    assert r["rank_active_days"] > 0.6 and r["around"]["verdict"] == "none"
    assert "like the ground around it" in r["around"]["headline"]


def test_a_place_that_flares_every_summer_reads_as_seasonal_and_cloud_is_judged_apart():
    rng = np.random.default_rng(4)
    summers = [d for y in (2020, 2021, 2022, 2023) for d in pd.date_range(f"{y}-07-01", f"{y}-08-31", freq="2D")]
    winters = [d for y in (2020, 2021, 2022, 2023) for d in pd.date_range(f"{y}-01-05", f"{y}-03-30", freq="20D")]
    base = background(rng, "2020-01-01", "2023-12-31", 10)
    r = analysis.compare(AREA, HEX, "2020-01-01", "2023-12-31", df=detections([base, at_hex(summers)]))
    assert r["verdict"] == "seasonal" and "4 of the 4 years" in r["detail"]
    s = r["season"]
    assert s["verdict"] == "seasonal" and "Aug" in s["months"] and "4 of 4 years" in s["detail"]
    assert "no marked season" in s["detail"] and "Tick" in s["detail"]
    assert "itself is seasonal" in r["around"]["detail"]

    days = pd.date_range("2020-01-01", "2023-12-31", freq="D")
    clear = pd.DataFrame({"day": days, "cloud_day": 0.2, "cloud_night": 0.2, "cells": 1})
    r = analysis.compare(AREA, HEX, "2020-01-01", "2023-12-31", df=detections([base, at_hex(summers)]), cloud=clear)
    assert r["season"]["cloud_verdict"] == "real" and r["periods"][0]["cloud"] == pytest.approx(0.2)

    # the same place also seen now and then in winter, under a sky that is 95% cloud outside summer
    murky = clear.assign(cloud_day=np.where(days.month.isin([6, 7, 8]), 0.1, 0.95))
    murky["cloud_night"] = murky["cloud_day"]
    r = analysis.compare(AREA, HEX, "2020-01-01", "2023-12-31",
                         df=detections([base, at_hex(summers), at_hex(winters)]), cloud=murky)
    s = r["season"]
    assert s["cloud_verdict"] == "cloud" and s["ratio"] > 2 > s["ratio_clear"] and "may be cloud" in s["detail"]


def test_short_ranges_small_areas_and_stray_hexagons_are_handled():
    rng = np.random.default_rng(5)
    df = detections([background(rng, "2023-07-01", "2023-07-20", 10), at_hex(pd.date_range("2023-07-05", "2023-07-15"))])
    r = analysis.compare(AREA, HEX, "2023-07-01", "2023-07-20", df=df)
    assert r["verdict"] == "too_short" and r["period"] == "week" and "six months" in r["detail"]
    assert len(r["daily"]) == 20 and sum(r["daily"]) == 11 and r["season"]["verdict"] == "too_short"
    big = analysis.compare(AREA, (11.0, 21.0, 60.0), "2023-07-01", "2023-07-20", df=df)
    assert big["verdict"] == "not_enough" and big["patches"] < analysis.MIN_PATCHES
    empty = analysis.compare(AREA, (10.5, 20.5, 6.0), "2021-01-01", "2023-12-31", df=detections([at_hex(["2022-01-01"])]))
    assert empty["verdict"] == "not_enough" and empty["detections"] == 0
    edge = analysis.compare(AREA, (10.02, 20.02, 6.0), "2021-01-01", "2023-12-31",
                            df=detections([background(rng, "2021-01-01", "2023-12-31", 10)]))
    assert any("outside the area" in c for c in edge["caveats"])
    assert edge["verdict"] == "not_enough" or edge["around"]["verdict"] == "not_enough"
    with pytest.raises(AreaError, match="inside the area"):
        analysis.compare(AREA, (30.0, 30.0, 6.0), "2023-07-01", "2023-07-20", df=df)
    with pytest.raises(AreaError, match="very small"):
        analysis.compare(AREA, (11.0, 21.0, 0.2), "2023-07-01", "2023-07-20", df=df)


def test_compare_endpoint_reads_the_store(http):  # noqa: F811
    t = pd.date_range("2024-01-01 12:00", "2024-12-30 12:00", freq="2D")
    rng = np.random.default_rng(6)
    n = 4000
    rows = pd.DataFrame({
        "lat": np.r_[np.full(len(t), HEX[0]), rng.uniform(10, 12, n)], "lon": np.r_[np.full(len(t), HEX[1]), rng.uniform(20, 22, n)],
        "acq_time": np.r_[t.to_numpy(), rng.choice(pd.date_range("2024-01-01 12:00", "2024-12-30 12:00", freq="D").to_numpy(), n)],
        "satellite": "N20", "night": False, "frp": 5.0, "conf": "n", "type": 2, "processing": "SP",
        "ti4": 330.0, "ti5": 290.0, "scan": 0.4, "track": 0.4})
    for tile in AREA.tiles():
        w, s, e, nn = __import__("hotspots.regions", fromlist=["tile_bounds"]).tile_bounds(tile)
        part = rows[(rows.lon >= w) & (rows.lon < e) & (rows.lat >= s) & (rows.lat < nn)]
        store.write_tile(part, store.tile_path("mirror", 2024, tile))
    body = {"geometry": GEO, "hex": {"lat": HEX[0], "lon": HEX[1], "km": HEX[2]},
            "start": "2024-01-01", "end": "2024-12-30", "satellites": ["N20"]}
    status, data = http("POST", "/api/compare", body)
    r = json.loads(data)
    assert status == 200 and r["verdict"] == "persistent" and r["n_periods"] == 12 and len(r["periods"]) == 12
    assert r["around"]["verdict"] == "persistent" and "static land source" in r["nasa_note"]
    assert http("POST", "/api/compare", dict(body, hex=None))[0] == 400
    assert http("POST", "/api/compare", dict(body, hex={"lat": "x", "lon": 1, "km": 2}))[0] == 400


# ---------------------------------------------------------------- land mask
def test_the_bundled_land_mask_knows_sea_and_lakes():
    import shapely
    from hotspots.sources import land
    rhodes = land.within(Area.from_bbox(27.65, 35.85, 28.3, 36.5))
    assert 0.25 < rhodes.area / (0.65 * 0.65) < 0.45                  # an island in its box
    assert rhodes.contains(shapely.Point(27.95, 36.15)) and not rhodes.contains(shapely.Point(27.7, 35.9))
    victoria = land.within(Area.from_bbox(32.5, -1.5, 33.5, -0.5))    # the middle of Lake Victoria
    assert not victoria.contains(shapely.Point(33.0, -1.0))


def test_sea_hexagons_are_not_compared_against():
    import shapely
    rng = np.random.default_rng(8)
    shore = shapely.box(20, 10, 21.3, 12)                              # land in the west, sea in the east
    df = detections([background(rng, "2021-01-01", "2023-12-31", 30, box=(20, 10, 21.3, 12))])
    plain = analysis.compare(AREA, HEX, "2021-01-01", "2023-12-31", df=df)
    masked = analysis.compare(AREA, HEX, "2021-01-01", "2023-12-31", df=df, land=shore)
    assert plain["sea_hexagons"] == 0 and masked["sea_hexagons"] > 100
    assert masked["patches"] + masked["sea_hexagons"] == plain["patches"]
    assert masked["patch_median_active_days"] > 0 == plain["patch_median_active_days"] or \
        masked["patch_median_active_days"] > plain["patch_median_active_days"]
    assert "left out" in masked["caveats"][0] and masked["land_share"] == 1.0
    wet = analysis.compare(AREA, (11.05, 21.7, 6.0), "2021-01-01", "2023-12-31", df=df, land=shore)
    assert any("of this hexagon is land" in c for c in wet["caveats"])
