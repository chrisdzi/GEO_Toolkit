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

## Cloud when the satellites passed (works, no key) {#cloud}

Tick **Cloud when the satellites passed** and a strip appears above the chart: for every
day, the share of your area that was under cloud when the satellites went over. Bright
is cloudy, dark is clear. An empty day under a bright strip means "could not see", not
"no fire". Hover a bar, or step to a day, to read the numbers for the day pass and the
night pass.

- Source: the [Open-Meteo](https://open-meteo.com) historical weather archive (ERA5 and
  newer weather models), hourly cloud cover, no key.
- How: up to 9 points on a quarter-degree grid are sampled inside your area (one point
  for a small area; fewer points for ranges of many years). At each, cloud cover is read
  around 13:30 and 01:30 local solar time, when the VIIRS satellites pass. The value for
  the area is the mean over the points.
- **It is a weather-model estimate at 10 to 25 km detail, not the satellite's own cloud
  mask.** NASA's fire files do not carry the cloud mask. Thin cloud a fire still shines
  through counts as cloud; smoke does not count at all. Use the daily photo from space
  to look at a particular day.
- Kept in `cloud/<year>/<point>.parquet` in your data folder and not downloaded twice
  (the current year is refreshed when 12 hours old).
- Only the sample points' coordinates and the dates are sent to Open-Meteo, and only
  when the box is ticked.

## Look closer at one place

After loading detections, press **Pick a place** and click inside your area. A hexagon
is put around the point; the **Size** slider makes it larger or smaller (about 2 to 120
km across). The whole area is cut into hexagons of exactly that size, on an equal-area
grid laid out from your point, and the chosen one is compared in three separate ways.
A second chart appears under the main one: the hexagon's active days per month (per
week for ranges up to 180 days). Click a reading in the side panel, or use the
"compared with" menu, to change what the chart compares against.

The measure everywhere is *active days*: days with at least one nominal- or
high-confidence detection. One big fire filling many pixels counts once per day.

1. **Against the whole area.** The line is the typical hexagon, the band reaches up to
   the busiest 5%. Reading: always hot (flares, steel works, volcanoes), seasonal, a
   one-off event, like the rest, or no clear pattern.
2. **Against its immediate surroundings**: the 18 hexagons in the two rings around it,
   dashed on the map. This is the comparison that separates a single hot place from a
   region that burns as a whole: a field in farmland that burns every spring looks like
   its neighbours, a factory or a strike site does not. It also says whether the gap is
   there all year or only in one season.
3. **Against its own season** (needs two years or more). How much of its activity falls
   in its best three months in a row (25% would be no season at all), in how many years
   that held, whether the area as a whole peaks at the same time, and which months were
   unusually busy compared with the same month in other years.

Comparisons 1 and 2 are made within the same month, so both sides share that month's
season and that month's cloud, and neither can cause the difference. A month "stands
out" when the hexagon is far above the others; the bar is set from the hexagons
themselves so that one burning just like the rest stands out in some month only about
1 time in 20, however long the range.

**Season and cloud are kept apart.** Winter is often both cloudy and free of fires, so
the two go together without being the same thing. The season is measured from the
detections alone. If the cloud strip is switched on, the tool then asks a separate
question: per *clear* satellite pass, are the busy months still busier than the quiet
ones? If yes, the season is real. If the difference mostly disappears, the quiet months
may only be hidden, and the result says so.

Where NASA's own screening marks many of the hexagon's detections as a static land
source (final data only), that is reported too.

**Sea and lakes are left out.** Water never burns, so counting a patch of sea as a quiet
place would make every place on land look busy. Hexagons that are less than half dry
land are not compared against; the result says how many were dropped. The land outline
is Natural Earth's 1:10m land and lakes (public domain), bundled with the tool: about
1 km detail, lakes from about 20 km², rivers not at all.

It is a description with its numbers shown, not a statistical test. Known weakness:
bare rock and desert are not masked, so they still count as quiet places and make a
hexagon on burnable land look somewhat busier than it is; the comparison with the
immediate surroundings suffers less. Nothing is downloaded for any of this.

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
