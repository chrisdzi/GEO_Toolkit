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

## A NASA FIRMS key (optional, free) {#firms-key}

Needed only to fetch the very newest days straight from NASA (planned for the next
version).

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
