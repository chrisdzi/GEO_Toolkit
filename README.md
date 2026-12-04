# GEO_Toolkit

Open satellite data made easy to pull, look at and analyse. The first tool is
**Hotspot Explorer**, for NASA's fire detections.

Draw an area on a world map, pick dates, and look at every fire detection NASA's
satellites recorded there: day by day on the map, and as a chart over time. Data is
downloaded once, kept on your computer, and never downloaded twice.

It runs on your own machine (Windows, macOS or Linux) and opens in your browser. No
account is needed to start.

> **Status: version 0.1, plus the first parts of 0.2.** The map, area drawing and saved
> areas, downloading (history and the newest days), the day view, tooltips, the chart,
> the last-24-hours world view and the daily photo from space work. New: a cloud strip
> above the chart, and a closer look at one place: a hexagon compared with the whole
> area, with the ground right around it, and with its own season.
> See [What is planned](#what-is-planned).

## Start

You need Python 3.11 or newer.

```
git clone https://github.com/chrisdzi/GEO_Toolkit.git
cd GEO_Toolkit
python -m venv .venv
.venv\Scripts\activate          (macOS/Linux: source .venv/bin/activate)
pip install -e .
hotspots serve
```

Your browser opens at `http://127.0.0.1:8780`. To see it working straight away, click
**try the example** (the July 2023 wildfire on Rhodes; it is built in, nothing is
downloaded). For your own place:

1. Zoom to a place and press **Draw area**. Click to add corners; double-click to finish.
2. Pick the dates.
3. Press **Show detections**. The first time, the tool downloads what it needs (a few
   seconds per year for most areas) and tells you first if it will take long.
4. Click the chart, use the arrow keys or press Play to move through the days. Hover a
   dot for its details.

Also on the map, without drawing anything: **Last 24 hours, whole world**, and **Photo
from space for the selected day** (NASA's daily image, so you can see cloud and smoke).
Name an area and press **Save** to keep it for next time.

The first download needs an internet connection; after that, everything you have
already fetched works offline (the background map still needs a connection).

## Where the data comes from

| What | From | Key needed |
|---|---|---|
| Fire detections, 2000 to a few days ago | The [Portolan mirror](https://github.com/portolan-mirrors/firms-catalog) of NASA's FIRMS archive on Source Cooperative | No |
| The most recent days, and the last 24 hours | NASA FIRMS directly (provisional data) | No; a free key makes it quicker |
| Daily photo from space | NASA GIBS, streamed | No |
| Cloud when the satellites passed (optional) | [Open-Meteo](https://open-meteo.com) weather archive: a model estimate, not the satellite's cloud mask | No |
| Background map | Sentinel-2 cloudless by EOX; OpenStreetMap | No |

Details, including how to get the free NASA key and how to reuse a bulk copy of FIRMS
you already hold, are in [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).

Downloaded data lives in a folder called `hotspot-data` in your home folder (change it
with `hotspots serve --data SOME/FOLDER`). It is plain parquet files, one per 5-degree
square of the world per year. Delete a file and it is downloaded again when needed.

## How to read what you see

Every dot is one **hot pixel** that a satellite flagged as it passed over.

- It is a pixel (375 m for VIIRS, 1 km for MODIS), not a point, and not a whole fire.
- Satellites pass about twice a day. A fire between passes is not seen.
- Cloud hides fires. **No dot does not mean no fire.** Tick "Cloud when the satellites
  passed" to see how much of your area was covered each day.
- Gas flares, steel works and volcanoes are hot every day. A dot there proves little.
- Faint dots are low-confidence detections, often sun glint. They are left out of the chart.
- The newest months are provisional ("near real time") and are replaced by NASA's final
  version a few months later; the tool swaps them in.

The satellites running today are NOAA-20 and NOAA-21. S-NPP stopped in November 2026 and
Terra in December 2026. More satellites mean more dots for the same fire, so compare
years with care.

## From the command line

```
hotspots fetch --bbox 36 47 38 49 --start 2024-01-01 --end 2024-12-31
```

```python
from hotspots import store
from hotspots.regions import Area

df = store.detections(Area.from_bbox(36, 47, 38, 49), "2024-01-01", "2024-12-31")
```

## What is planned

- Activity compared with what is typical for the time of year.
- Places that repeat (fixed sources), shown on the map.
- Export (CSV, GeoJSON), place search.
- Later: other satellites (ECOSTRESS, Sentinel-2 by date, Sentinel-1 radar).

## Tests

```
pip install -e .[dev]
pytest
```

The tests use made-up data and need no network.

## Credits and disclaimer

Fire data: NASA FIRMS (LANCE), republished by the Portolan project. We acknowledge the
use of data from NASA's Fire Information for Resource Management System (FIRMS), part of
NASA's Earth Science Data and Information System (ESDIS). NASA provides the data "as is"
and advises against using it for tactical decisions or to judge conditions at a local
scale. This project is not affiliated with or endorsed by NASA.

Full credits and terms for every data source and map layer: [ATTRIBUTION.md](ATTRIBUTION.md).
Code: MIT licence.
