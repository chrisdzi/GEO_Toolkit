# Credits and terms

The code in this repository is MIT-licensed. The data and map tiles it shows belong to
their providers. If you publish maps or numbers made with this tool, credit them too.

## Fire detections

**NASA FIRMS / LANCE** (VIIRS 375 m and MODIS 1 km active fire products).
NASA data is open; NASA asks to be acknowledged as the source:

> We acknowledge the use of data from NASA's Fire Information for Resource Management
> System (FIRMS) (https://earthdata.nasa.gov/firms), part of NASA's Earth Science Data
> and Information System (ESDIS).

NASA's disclaimer applies: the data is provided "as is" with no warranty, and use "for
tactical decision-making or informing about conditions at a local scale" is not advised.
See https://www.earthdata.nasa.gov/data/projects/lance/disclaimer . This project is not
affiliated with or endorsed by NASA.

Citations: Schroeder et al. 2016 (doi:10.1016/j.rse.2015.08.032, VIIRS 375 m);
Giglio et al. 2016 (doi:10.1016/j.rse.2016.02.054, MODIS Collection 6).

The newest days and the last-24-hours view are read from FIRMS directly (its public
"active fire" files, or its area API when you add your own key).

The built-in example (`hotspots/data/example.parquet`, about 3,000 detections of the
July 2023 Rhodes wildfire) is NASA FIRMS data and carries the same acknowledgement.

**Portolan FIRMS mirror** on Source Cooperative
(https://github.com/portolan-mirrors/firms-catalog): the route by which history is
downloaded. It republishes NASA's archive as GeoParquet, data released as CC0. It is a
volunteer project; please do not hammer it.

## Cloud

**Open-Meteo** historical weather API (https://open-meteo.com), used for the optional
cloud strip. Weather data by Open-Meteo.com, licensed CC BY 4.0; it draws on Copernicus
ERA5 reanalysis (Hersbach et al., 2023, Copernicus Climate Change Service). The free
service is **for non-commercial use** and has daily request limits; commercial use needs
an Open-Meteo subscription.

## Land outline

**Natural Earth** 1:10m land and lakes (https://www.naturalearthdata.com), public domain,
taken from https://github.com/nvkelso/natural-earth-vector. Bundled as
`hotspots/data/land.parquet` (rebuilt by `tools/make_land.py`) and used to leave sea and
lakes out of the hexagon comparison. Made with Natural Earth.

## Map

| Layer | Provider | Terms |
|---|---|---|
| Satellite image (default) | Sentinel-2 cloudless, https://cloudless.eox.at, by EOX IT Services GmbH (contains modified Copernicus Sentinel data 2024) | CC BY-NC-SA 4.0: **non-commercial use only**; commercial use needs a licence from EOX |
| Labels on the satellite image | EOX overlay, © OpenStreetMap contributors | As above; OpenStreetMap data is ODbL |
| Daily photo from space (optional layer) | NASA Global Imagery Browse Services (GIBS), part of NASA's Earth Science Data and Information System (ESDIS), https://www.earthdata.nasa.gov/gibs | Open; NASA asks for the acknowledgement "We acknowledge the use of imagery provided by services from NASA's Global Imagery Browse Services (GIBS), part of NASA's Earth Science Data and Information System (ESDIS)." |
| Grey maps (dark and light) | The street map tiles below with the colour removed in the browser; © OpenStreetMap contributors | ODbL, as the street map |
| Street map | © OpenStreetMap contributors, https://www.openstreetmap.org/copyright | ODbL; tile server for light interactive use only |

If you use the tool commercially, switch to the street map or point the tool at a base
map you are licensed for.

## Software bundled in this repository

- **Leaflet 1.9.4** (`hotspots/static/vendor/leaflet/`), BSD 2-Clause,
  © 2010-2023 Volodymyr Agafonkin, © 2010-2011 CloudMade. https://leafletjs.com
