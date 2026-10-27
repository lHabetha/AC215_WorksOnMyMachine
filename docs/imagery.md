# Imagery: sources and the router

Written 27 Oct 2026. Decision (Linus, 27 Oct): free imagery wherever it exists, Sentinel-2 everywhere else; paid
imagery only after quotes that allow LLM analysis, kept tags and commercial use. Research, licences per country,
measured throughput and the cost of each option: [imagery sourcing report](https://claude.ai/artifact/Nt9LhiB5N4zpwXWaxAAnmA)
(notes with sources in the project files, `imagery-research/`).

## The router (`src/tools/earthgrep_tools/sources.py`)

Every image goes through `imagery_chip(lon, lat, size_m, px)`: the agent's image checks, the chips the app shows
(`/api/v1/chips/{chip_id}`) and the cluster-tagging batch. The router:

1. finds the point's region (`states.region_of`, the index's 590 regions) and keeps the configured sources
   (`EARTHGREP_IMAGERY_SOURCES`, default `naip,sentinel2`) that cover its country; at sea, only global sources;
2. tries them sharpest first; the first chip that fills at least `imagery_min_coverage` (0.9) of the square wins;
3. on no data, a partial chip or a failed read it goes on to the next source, and returns the best partial chip if
   none is full. Sentinel-2 is the last resort everywhere.

Each `Chip` carries `source`, `native_gsd_m`, `captured` and `attribution`. The agent passes a line with these to the
vision model ("Image: Sentinel-2 satellite image, 1200 m wide, 10 m per pixel, taken 2026-08."), so that it answers
"unsure" when an object is too small to see.

`EARTHGREP_IMAGERY_SOURCES=naip` restores the MS2 behaviour (NAIP only).

## Sources

| Source | Where | GSD | Licence | Module | Status |
|---|---|---|---|---|---|
| `naip` | contiguous US | 0.3–0.6 m, newest 2023 | public domain | `imagery.py`, `naip.py` | live |
| `sentinel2` | everywhere | 10 m, last 18 months, ≤ 20 % cloud per tile | Copernicus open licence, commercial OK | `sentinel2.py` | live |
| national orthophotos | FR, ES, DE (16 states), PL, NL, AT, CZ, CH, BE, DK, FI, UY, ON, QC | 0.1–0.5 m | open (CC BY 4.0, Licence Ouverte, dl-de, OGL) | WMS/WMTS reader | next PR |
| `cbers4a` | Brazil | 2 m | CC BY 4.0 | STAC + COG, own cloud check | next PR |

All of these allow commercial use, keeping chips and sending them to an LLM, with attribution. Not used, on purpose:
Google, Mapbox and Esri tiles (their terms forbid image analysis or ML use) and Planet NICFI (ended 2025,
non-commercial).

## Sentinel-2 details

Element 84 Earth Search STAC (`sentinel-2-l2a`), the `visual` (TCI) COG read with the NAIP windowed read
(`naip.read_rgba`). Cloud cover is only known per 110 km tile, so the least cloudy 5 % bucket wins, then the newest
scene; chips across a tile edge are filled from the next scenes (at most 4). The search window starts on the first of
a month, so chip ids stay the same for a month. Measured 27 Oct 2026: 161 chips/s from us-west-2, no rate limit seen.
