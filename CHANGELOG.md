# Changelog

Newest first. What changed and why, in plain words.

## 2026-12-04 — land mask: sea and lakes are left out of the comparison

- Hexagons that are less than half dry land are no longer compared against, and the
  result says how many were dropped. Why: sea never burns, so sea hexagons counted as
  quiet places and made every place on land look busy (on the Rhodes example 99 of 157
  hexagons were sea; the burnt hexagon's rank went from 92% to 79%).
- New bundled file `hotspots/data/land.parquet` (4 MB): Natural Earth 1:10m land and
  lakes, public domain; built by `tools/make_land.py`, read by `hotspots/sources/land.py`.
  Nothing is downloaded at run time. Bare ground is still not masked.

## 2026-12-04 — look closer at one place: a hexagon against the rest

Asked for by the user. Replaces the drawn sub-area of the entry below.
- **Pick a place** on the map; a hexagon is put around it and a slider sets its size.
  The area is cut into hexagons of the same size (equal-area grid laid out from the
  chosen point), which gives a fair set of places to compare with.
- Three separate readings, each with its numbers: against the whole area; against its
  **immediate surroundings** (the 18 hexagons around it, dashed on the map), which tells
  one hot place from a region that burns as a whole; and against its **own season**
  (share of activity in the best three months, how many years it repeated, whether the
  area peaks at the same time, months unusually busy for the time of year).
- **Season and cloud are handled separately**: the season comes from the detections; if
  cloud is loaded, busy and quiet months are compared again per clear pass, and the
  result says whether the quiet months are quiet or may only be hidden.
- A second chart under the main one shows the hexagon's active days per month against
  whichever comparison is chosen (line, band, bright bars where it stands out).
- NASA's own "static land source" flag is reported when it marks many of the detections.
- `hotspots/analysis.py` rewritten; `POST /api/compare` now takes `hex: {lat, lon, km}`.
  The yellow sub-area line on the main chart is gone. Tests: 13 in `tests/test_v2.py`.

## 2026-12-04 — cloud strip and sub-area comparison (first parts of V2)

- **Cloud when the satellites passed** (tick box under "Also show"): a strip above the
  chart shows, per day, the share of the area under cloud at the day and night passes
  (bright = cloudy); the numbers are in the bar tooltip and beside the selected day.
  Why: an empty day can mean "no fire" or "could not see", and FIRMS files do not say
  which. Source: Open-Meteo's weather archive, sampled at up to 9 points in the area and
  kept in `cloud/` in the data folder. It is a weather-model estimate, not the
  satellite's own cloud mask; the page and docs say so. New: `hotspots/sources/cloud.py`,
  `POST /api/cloud`.
- **Compare a part of it** (section 4): draw a sub-area; it is compared with same-size
  patches of the rest of the area and read as always hot, seasonal, a one-off event,
  like its surroundings, or no clear pattern, with the numbers. The sub-area is a yellow
  line on the chart, with marks where it stood out. New: `hotspots/analysis.py`,
  `POST /api/compare`. No land mask yet (said in the result).
- Tests: `tests/test_v2.py` (11 tests, no network).

## 2026-12-04 — version 0.1.0 (V1)

- The photo from space is now a true overlay: it sits in its own layer above whichever
  base map is chosen (and above the satellite map's labels), with a faint-to-solid
  slider. It no longer looks like, or interferes with, the satellite base map.
- The dark grey map is the default base map.
- Removed the date shortcut buttons (30 days, 1 year, 5 years, since 2012): the two date
  boxes are the only date controls.
- Removed the "Not connected yet" list from the map's side panel. Planned sources are
  still described on the Data sources tab.
- README title is GEO_Toolkit (the repository's name); licence copyright is chrisdzi.

## 2026-12-04 — grey maps, red dots, pixel-size squares, one VIIRS tick box

Asked for by the user after trying the page.
- Base maps: "Grey map, dark" and "Grey map, light" (OpenStreetMap tiles with the colour
  removed by a CSS filter, so no new provider or key). The chosen base map is remembered.
- Dots are red for fire and coloured by sensor, not by satellite: VIIRS red, MODIS pale
  red with a dark edge. The chart is stacked the same way; its tooltip still lists each
  satellite.
- From zoom 10 a detection is drawn as a square the size of its pixel (the scan and
  track sizes NASA reports per detection: about 375 m for VIIRS, 1 km for MODIS, larger
  toward the edge of the swath), with the centre marked. Drawn upright; the real pixel
  is turned a few degrees with the orbit. Hovering anywhere inside the square shows the
  tooltip. MODIS is drawn under VIIRS.
- Satellites are grouped: one tick box for VIIRS and one for MODIS, each with a "choose"
  link to tick single satellites. Reason: the satellites of one sensor give the same
  product, so most users never need them apart.
- Because more satellites mean more detections of the same fire, the chart now marks the
  dates inside the range where a ticked satellite starts or ends ("S-NPP ends"), and
  the bar tooltip says when fewer of the ticked satellites were flying.
- The play controls wrap in a narrow window instead of running under the side panel.

## 2026-12-04 — example area, automatic tests, checks before release

- Built-in example: "try the example" opens the July 2023 Rhodes wildfire from a small
  file inside the package (`hotspots/data/example.parquet`, 84 kB, 3,168 detections), so
  a new user sees real data with no download and no internet. `tools/make_example.py`
  rebuilds it.
- `.github/workflows/test.yml`: the tests run on Windows, macOS and Linux (Python 3.11
  and 3.13) from a normal install, and check the page and example are in the package.
- Duplicate check between the mirror and the newest days now treats the same satellite
  and pixel within two minutes as one detection. Reason: NASA's archive files and its
  API stamp some NOAA-21 passes one minute apart (found when comparing counts).
- Checked by hand, not by the tests:
  - Fresh environment (Python 3.14, newest duckdb 2.0 / pandas 3.1), no key: install
    43 s, then 41 s from starting the server to first real detections; 25 tests pass.
  - Counts against NASA's own API (final data, 5 UTC days, 2024) for an inland box
    (Zambia, 35,719 rows), a coastal one (Portugal, 30,736) and a high-latitude one
    (Yakutia, 289): identical for NOAA-20, S-NPP, Terra and Aqua; NOAA-21 within 0.1%
    (the one-minute stamps move a few rows across midnight).

## 2026-12-04 — newest days, last 24 hours, saved areas, daily photo

- Newest days (`hotspots/sources/recent.py`): the public mirror was 8 days behind NASA,
  so a range ending in the last 45 days now also fetches the days after the mirror's last
  one straight from NASA. With a FIRMS key only the area's 5-degree squares are asked
  for (seconds, up to 30 days back); without one NASA's 7-day world files are downloaded
  once and shared (about 55 MB). Stored as `tiles/recent/<year>/<tile>.parquet`,
  refreshed after 3 hours. A detection held by both sources is returned once.
- Days nothing covers are hatched in the chart and labelled "no data, not zero"
  (`store.coverage`, `no_data` in the points reply), so a hole never reads as a quiet day.
- "Last 24 hours, whole world" tick box (`GET /api/last24`, NASA's keyless 24-hour files,
  refreshed hourly). Works before any area is drawn.
- Saved areas: name an area to keep it (`hotspots/areas.py`, `areas.json` in the data
  folder, `/api/areas`).
- "Photo from space for the selected day": NASA GIBS true-colour image under the dots,
  to see cloud and smoke. Streamed, nothing stored.
- Stop now interrupts the read that is running (about a second) instead of waiting for
  the current square to finish.
- The key is stripped from every error message. 24 tests.
- Not yet: an example area that opens offline, export, typical range for the season,
  cloud strip, sub-area comparison, a run from a clean install.

## 2026-12-03 — first working slice

- New project. `hotspots serve` opens a local page: world map (Sentinel-2 imagery with
  labels, or a street map), draw an area, pick dates and satellites, download, then step
  through the days with tooltips and a chart of detections per day.
- Store: plain parquet files, one per 5-degree square per year
  (`tiles/<source>/<year>/<tile>.parquet`). A file that exists is held, so nothing is
  downloaded twice; this year's squares and squares with provisional data are refreshed
  when stale. `store.detections(area, start, end)` is the one query.
- History comes from the public Portolan mirror (no key). The spatial filter must stay
  the only position filter in that query: with a second one DuckDB reads the whole year
  (20 s to minutes instead of 4 s).
- Optional `[local_archive]` setting reads complete years from an existing bulk copy.
- The server listens on 127.0.0.1 only and refuses requests from other hosts or pages.
- 15 tests on made-up data, no network needed.
- Not yet: the newest days from NASA's API, last-24-hours view, saved areas, typical
  range for the season, cloud, sub-area comparison, export.
