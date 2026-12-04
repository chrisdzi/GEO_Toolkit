# Changelog

Newest first. What changed and why, in plain words.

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
