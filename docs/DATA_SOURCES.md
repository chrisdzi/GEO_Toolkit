# Data sources

What the tool can read today, what needs setting up, and what is planned.

## Fire detections (works, no key) {#firms}

NASA's FIRMS service publishes every "active fire" detection from the VIIRS sensors
(375 m pixels; satellites S-NPP 2012 to Nov 2026, NOAA-20 since 2018, NOAA-21 since 2023)
and the MODIS sensors (1 km pixels; Terra 2000 to Dec 2026, Aqua since 2002).

The tool reads history from the **Portolan mirror**, a public copy of NASA's whole
archive stored as one file per year and sorted in space, so only the part covering your
area is transferred: typically 5 to 15 MB and under 10 seconds per year.

- Address: `https://data.source.coop/portolan-mirrors/firms-catalog/detections/year=YYYY/detections.parquet`
- No account, no key.
- The world is cut into fixed 5-degree squares. Drawing a small area still downloads its
  whole square for the years you ask for; any other area in that square is then instant.
- The mirror is run by volunteers and can be several days behind. Every read is checked
  against the expected layout; if the layout changes the tool stops and says so instead
  of saving bad data.
- To use another copy, put this in `settings.toml` in your data folder:

  ```toml
  [mirror]
  url = "https://example.org/firms/year={year}/detections.parquet"
  ```

Older data is "final" (NASA calls it standard processing). The newest two to five months
are "near real time": provisional positions and no fire-type flag. The tool re-downloads
squares that still hold provisional data once they are a month old, and final rows
replace provisional ones.

## The newest days and the last 24 hours (works, no key) {#recent}

The mirror can be a week behind. For a date range that ends in the last 45 days the tool
also fetches the days after the mirror's last one straight from NASA, as near-real-time
(provisional) data. It refreshes them when they are more than 3 hours old.

- **Without a key** it downloads NASA's world files of the last 7 days (three files,
  about 55 MB together, kept as one 14 MB file in `recent/` in your data folder and
  shared by every area). If the mirror is more than 7 days behind, the days in between
  cannot be fetched this way. The chart hatches them as "no data"; they are not zero.
- **With a key** it asks NASA for your 5-degree squares only: a few seconds, and up to
  30 days back, so there is no hole.

A detection held by both the mirror and the newest-days file is counted once.

**Last 24 hours, whole world** (the tick box on the map) reads NASA's keyless 24-hour
world files (about 8 MB, refreshed hourly). It needs no area and no key.

Addresses: `https://firms.modaps.eosdis.nasa.gov/data/active_fire/<sensor>/csv/<name>_Global_<24h|7d>.csv`
and, with a key, `https://firms.modaps.eosdis.nasa.gov/api/area/csv/<key>/<source>/<west,south,east,north>/<days>/<date>`.

## A NASA FIRMS key (optional, free) {#firms-key}

Not required. It makes the newest days quicker to fetch and lets them reach back 30
days instead of 7 (see above).

1. Go to https://firms.modaps.eosdis.nasa.gov/api/map_key/ and enter your email.
2. NASA emails you a key (a 32-character code).
3. Create a file named `.env` in your data folder containing one line:

   ```
   FIRMS_MAP_KEY=paste-your-key-here
   ```

The key stays on your computer. It is never shown in the page or written to logs. Do not
put it in a public repository.

## A FIRMS archive you already hold (optional) {#local-archive}

If you already keep a bulk copy of FIRMS as parquet, the tool can read complete years
from it in place instead of downloading them. See the layout it expects at the top of
`hotspots/sources/local_archive.py`, then add to `settings.toml` in your data folder:

```toml
[local_archive]
archive = "D:/firms/archive"
api = "D:/firms/api"
inventory = "D:/firms/inventory.parquet"
```

Nothing is ever written to that folder.

## Daily photo from space (works, no key) {#imagery}

**Photo from space for the selected day** puts NASA's true-colour image of that day
under the dots, so you can see where cloud or smoke hid the ground. It is streamed from
NASA GIBS (the service behind NASA Worldview); nothing is stored. Detail stops at about
250 m, so it blurs when you zoom far in. Images are from NOAA-20 (2024 on), S-NPP
(2016 to 2023) and Terra (earlier). Today's image fills in as the day goes on.

## Saved areas

Name an area and press Save. Saved areas are kept in `areas.json` in your data folder,
a plain text file you can copy to another computer.

## Planned, not built

### ECOSTRESS surface temperature {#ecostress}

70 m thermal images from an instrument on the space station. Needs a free NASA Earthdata
login. Passes are irregular and many are cloudy.

### Sentinel-2 images by date {#sentinel-2}

10 m optical images every few days (the default base map is already a cloud-free
Sentinel-2 mosaic, but not for a chosen date). Dated images need a free Copernicus Data
Space account or a download per scene.

### Sentinel-1 radar {#sentinel-1}

Radar images that see through cloud and at night. Note that Sentinel-2 carries no radar:
Sentinel-1 is the radar mission.
