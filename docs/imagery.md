# Imagery: sources and the router

Written 27 Oct 2026. Decision (Linus, 27 Oct): free imagery wherever it exists, Sentinel-2 everywhere else; paid
imagery only after quotes that allow LLM analysis, kept tags and commercial use. Research, licences per country,
measured throughput and the cost of each option: [imagery sourcing report](https://claude.ai/artifact/Nt9LhiB5N4zpwXWaxAAnmA)
(notes with sources in the project files, `imagery-research/`).

## The router (`src/tools/earthgrep_tools/sources.py`)

Every image goes through `imagery_chip(lon, lat, size_m, px)`: the agent's image checks, the chips the app shows
(`/api/v1/chips/{chip_id}`) and the cluster-tagging batch. The router:

1. finds the point's region (`states.region_of`, the index's 590 regions) and keeps the configured sources
   (`EARTHGREP_IMAGERY_SOURCES`, default `naip,ortho,cbers4a,sentinel2`; `ortho` expands to every national orthophoto source)
   that cover its region or country; at sea, only global sources;
2. tries them sharpest first; the first chip that fills at least `imagery_min_coverage` (0.9) of the square wins;
3. on no data, a partial chip or a failed read it goes on to the next source, and returns the best partial chip if
   none is full. Sentinel-2 is the last resort everywhere. Each fallback is logged ("imagery fallback", with the
   source that answered and why the sharper ones did not).
4. A rate limit is never hidden by a fallback: HTTP 429, a message saying "rate limit", or a 403 from the first
   source is raised, so a throttled batch stops instead of quietly tagging everything from Sentinel-2.

Each `Chip` carries `source`, `native_gsd_m`, `captured` and `attribution`. The agent passes a line with these to the
vision model ("Image: Sentinel-2 satellite image, 1200 m wide, 10 m per pixel, taken 2026-08."), so that it answers
"unsure" when an object is too small to see.

`EARTHGREP_IMAGERY_SOURCES=naip` restores the MS2 behaviour (NAIP only).

## Sources

| Source | Where | GSD | Licence | Module | Status |
|---|---|---|---|---|---|
| `naip` | contiguous US | 0.3–0.6 m, newest 2023 | public domain | `imagery.py`, `naip.py` | live |
| `sentinel2` | everywhere | 10 m, last 18 months, ≤ 20 % cloud per tile | Copernicus open licence, commercial OK | `sentinel2.py` | live |
| national orthophotos (25 services) | FR + French Guiana, ES, NL, CH, AT, CZ, PL, Flanders + Brussels, UY, Ontario, Québec; DE: 14 states (all but Lower Saxony and Bremen) | 0.08–0.5 m | CC BY 4.0, Licence Ouverte, dl-de, OGD, OGL | `ogc.py` (WMS, WMTS/XYZ, ArcGIS export) | live |
| more orthophotos | Lower Saxony (server was down at the check), Bremen and Wallonia (licence unclear), Denmark and Finland (free key needed) | 0.1–0.25 m | open | `ogc.py` rows | to add |
| `cbers4a` | Brazil | 2 m, last 12 months | CC BY 4.0 (INPE) | `cbers.py` (STAC + COG, own cloud screen) | live |

All of these allow commercial use, keeping chips and sending them to an LLM, with attribution. Not used, on purpose:
Google, Mapbox and Esri tiles (their terms forbid image analysis or ML use) and Planet NICFI (ended 2025,
non-commercial).

## Sentinel-2 details

Element 84 Earth Search STAC (`sentinel-2-l2a`), the `visual` (TCI) COG read with the NAIP windowed read
(`naip.read_rgba`). Cloud cover is only known per 110 km tile, so the least cloudy 5 % bucket wins, then the newest
scene; chips across a tile edge are filled from the next scenes (at most 4). The search window starts on the first of
a month, so chip ids stay the same for a month. Measured 27 Oct 2026: 161 chips/s from us-west-2, no rate limit seen.

## National orthophoto details

One row per service in `ogc.ORTHO_SOURCES` (name, area, typical GSD, kind, URL, credit, licence). WMS sources in a
national grid (UTM, EPSG:2180) are asked for the chip's bounds in that grid and reprojected; tile sources use the
zoom just finer than the chip, capped at z18 (at most 16 tiles, stepping out for larger chips). Outside a service's
coverage it answers 404, transparent, white or black pixels; these count as no data, so a chip on a border has
coverage below 1 and the router moves on. A WMS that answers with an XML exception is a failed read. Each source
allows 8 requests in flight per process (none publishes a limit; Géoplateforme's WMS allows 40 req/s). Measured
27 Oct 2026: 39–74 chips/s from German WMS, 4–18 chips/s from WMTS, no throttling in ~18,800 requests.
`uv run pytest -m network src/tools/tests/test_ogc.py` reads one real chip per source.

## CBERS-4A details

INPE Brazil Data Cube STAC (`CB4A-WPM-PCA-FUSED-1`), the `tci` COG (uint8 RGB, 2 m, UTM, nodata 0) read with the NAIP
windowed read. Items carry no cloud cover and no projection fields, so scenes are read newest first, the CRS comes from
the COG header, and pixels that are bright and grey (every band >= 215, spread <= 30) count as cloud; clouded parts
are filled from older scenes (at most 4), and a chip still under 90 % sends the router to Sentinel-2. White sand, salt
flats and white roofs are screened out too, so those fall back to Sentinel-2 as well.

## Cluster-tagging sample

`python -m earthgrep_tools tag-sample BUILD_DIR --out tag-sample.parquet` (`tagsample.py`) picks ~40 cells per
cluster for the tagging batch, preferring regions where the router has imagery at <= 2 m (orthophotos, NAIP,
CBERS-4A). A cluster with at least 10 cells and 5 % of its cells in such regions is sampled only there (topped up from
the rest if they hold fewer than 40); other clusters are sampled in proportion to their cells everywhere. Each row
names the router's expected source and GSD. Run it on the search box, where the build is on local disk.
