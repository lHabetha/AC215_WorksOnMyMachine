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

## Images of a year (`imagery_chip(..., year=2019)`)

Older-year and change searches check places on photos of the year searched (Linus, 4 Nov 2026). With `year`, a chip
counts only if its real capture date is within a year of it (2018-01-01 to 2020-12-31 for 2019; `models.year_window`);
the name of a release or mosaic never counts. Only the sources that can pick an image by date are tried, sharpest
first; a chip without a date or outside the window counts as no imagery. Without `year` nothing changes.

| Source | How it finds the year | Checked live (5 Nov 2026) |
|---|---|---|
| `naip` | Planetary Computer STAC search (`pc_stac_url`) for NAIP items over the chip acquired in the window, the campaign nearest the year first (a tie: the newer); the COGs are then read as in the `direct` backend. The footprint index cannot do this: it keeps only the newest item per quarter quad. | Worcester MA lists the 2012, 2014, 2016, 2018, 2021 and 2023 campaigns; a 2017 chip came from 2018-11-07 |
| `esri` (Wayback) | The World Imagery Wayback releases (`wayback_config_url`); each release's metadata layer gives the photo's capture date near the chip's centre (SRC_DATE). The release is picked by the rule below, the same one the map's year slider uses. Same rules as `esri`: only with `AGENT_CHECK_ESRI`, per-query chips, nothing stored beyond the 24 h chip cache; credit: the Wayback copyright text with the release date, not the live World Imagery one. | Worcester: the "2017" release shows an April 2011 photo; by the dates read there, a 2017 chip comes from the 2019-01-09 release, photo of 2017-05-04 (also in the 2018-06-06 to 2019-05 releases: the newest candidate wins). Munich 2019: photo of 2019-07-04 (with the earlier binary search) |
| `sentinel2` | Scenes of that calendar year only, least cloudy first; within a 5 % cloud bucket the scene nearest local midsummer (1 Jul north, 1 Jan south), so fewer snow scenes | Munich 2018: 2018-07-01 scene; Worcester 2017: 0.2 % cloud scenes |

Orthophotos and CBERS are skipped for a year: they serve one current image without a per-point date. The EOX
s2cloudless yearly mosaics (also free for non-commercial use) were not needed: a mosaic has no single capture date,
the STAC scenes do.

### Which Wayback release (backend and frontend)

One rule, in `esri.py` (`candidates`, `closest`) and in the frontend's `lib/wayback.ts` (`candidates`, `closest`),
tested on the same Worcester data on both sides (`src/tools/tests/test_wayback.py`, `wayback.test.ts`), so a chip the
agent checks and the map's year slider show the same release for a year at the same spot and zoom:

1. **Candidates:** the first release of each quarter of the year and of the next year, and of each half of the year
   after: at most 10 (a photo is published months to ~2 years after it is taken; near Worcester the May 2017 photo is in
   the releases of Jun 2018 - May 2019).
2. **Where:** each candidate's metadata layer for the zoom shown (layer 23 - z) at the point rounded to 0.001 deg
   (~100 m: the chip's centre, the map's centre). The answer is cached per release, layer and rounded point.
3. **Pick:** of the photos whose real capture date is within +-1 year of the year (`models.year_window`), the one
   captured closest to 1 July of the year; a tie (the same photo in several releases) goes to the newer release. None
   within a year: the next source (backend: Sentinel-2 of that year; map: the EOX Sentinel-2 mosaic of that year).

All candidates are asked at once, so nothing is assumed about how the photo at a point changes from release to release
(the old binary search assumed photos never get older, which Worcester's Jan 2018 release breaks). A candidate that
does not answer is left out. Backend guards (`ToolSettings`): one attempt per metadata request with
`wayback_metadata_timeout_s` (4 s), their own semaphore (`wayback_metadata_concurrency`, 10; the tiles keep
`esri_max_concurrency`), and a per-process breaker: after `wayback_breaker_failures` (5) failed requests in a row
Wayback is skipped for `wayback_breaker_s` (90 s). A failed lookup (also a 429) is a plain source failure, never a rate
limit the agent waits for; when releases did not answer and none of the others has a photo, the chip is not cached as
"no photo". The map keeps the release it showed at a spot when a lookup there times out.

**Faster older-year chips (backend only, both off by default; dev and app run `wayback_first_releases=3` since 28 Nov
2026, `infra/aws/app/dev.env`, the race stays off).** Measured 25 Nov 2026 on the research VM with the 130
places of one Ontario query ("deforested areas in Ontario since 2020": 30 OSM examples checked on 2020 images, 100
change results checked on 2020/newest pairs, 16 fetches at a time as the checker does): Wayback took 6-10 s per chip
(median), mostly queueing ~1,330 metadata lookups through the semaphore of 10, and found a 2020 photo at only 44 % of the
places; Sentinel-2 alone took ~0.5 s per chip. The source changed ~1 in 6 change labels, but against Hansen forest loss
2021-2025 the difference in accuracy (0.65-0.67 with Esri, 0.61-0.63 without) is within noise at 100 places
(`experiments/imagery-year-speed/README.md`). Two flags cut Wayback's wait and keep part of the sharp images:
- `wayback_first_releases` (`EARTHGREP_TOOLS_WAYBACK_FIRST_RELEASES`, 0 = off; 3 suggested): ask the newest candidate
  and the two released closest to a year after 1 July of the year first (`esri.first_round`). A photo within the window
  among them is taken (it can be another release, rarely another photo, than the map's pick); if the newest candidate's
  photo is older than the window, the older releases are not asked (no chip cached); otherwise the rest are asked.
- `imagery_year_race_s` (`EARTHGREP_TOOLS_IMAGERY_YEAR_RACE_S`, 0 = off): when Wayback's turn comes, the Sentinel-2 chip
  starts too, and Wayback counts only if it answers within that many seconds ("imagery race lost" in the logs).

How the map's year slider switches years (`src/frontend/src/lib/wayback.ts`, `src/frontend/src/app2/yearImagery.ts`;
Linus, 18 Nov: switching between older years was buggy where one photo serves several years):

- **Same photo, no reload.** One photo is often the choice for two or three years (Worcester: the Jun 2021 photo for
  2020, 2021 and 2022, from three releases; a place whose newest photo is from 2019: the same photo for 2019 and
  2020). When the new year's choice has the same capture day and provider, the map keeps the layer it shows.
- **No flash.** A new year's layer loads over the one shown, which goes only once the new one has loaded, so today's
  photo never shows through in between.
- **Nothing asked twice.** The slider's metadata requests are never aborted: a lookup the user leaves (another year,
  the map moved) stops waiting, but its answers are cached, so going back to that year is instant. Only the prefetch's
  queued requests stop with its round. A slider lookup never waits for a request still in the prefetch's queue; it
  asks too, and the first answer counts.
- **Late answers count.** The metadata services took 1-60 s per request on 18 Nov. After the slider's 6 s, the map
  shows the best photo so far (or the Sentinel-2 mosaic with "finding the photo…" when none has answered yet), and
  each later answer redoes the choice; a better photo then goes on the map.

The map looks a picked result up at the result's own point (not the map centre, which for a fitted outline is the
box's middle), and fetches it ahead for older-year and change rounds (`src/frontend/src/app2/imageryPrefetch.ts`): for
the first 20 listed results and any one picked or hovered, each year's release is chosen there and the 3 x 3 tiles
around it at the zoom the map shows it at are fetched once, at most 4 requests at a time, aborted when the round goes;
nothing is stored beyond the browser's HTTP cache (Esri tiles: max-age 1 day). Per query, on the results shown, as
the `esri` rule allows; the cost is at most ~10 metadata requests and ~9 tiles per result and year.

## Sources

| Source | Where | GSD | Licence | Module | Status |
|---|---|---|---|---|---|
| `naip` | contiguous US | 0.3–0.6 m, newest 2023 | public domain | `imagery.py`, `naip.py` | live |
| `sentinel2` | everywhere | 10 m, last 18 months, ≤ 20 % cloud per tile | Copernicus open licence, commercial OK | `sentinel2.py` | live |
| national orthophotos (29 services) | FR + French Guiana, ES, NL, CH, AT, CZ, PL, FI and DK (free keys), Flanders + Brussels, Wallonia, UY, Ontario, Québec; DE: 15 states (all but Bremen) | 0.08–0.5 m | CC BY 4.0, Licence Ouverte, dl-de, OGD, OGL, Dataforsyningen | `ogc.py` (WMS, WMTS/XYZ, ArcGIS export) | live |
| more orthophotos | Bremen (licence unclear) | 0.1–0.25 m | open | `ogc.py` rows | to add |
| `cbers4a` | Brazil | 2 m, last 12 months | CC BY 4.0 (INPE) | `cbers.py` (STAC + COG, own cloud screen) | live |
| `esri` | everywhere, after the sources above, before Sentinel-2; only with `AGENT_CHECK_ESRI` | from the zoom found (~0.5 m where Esri has it), date unknown (a year: Wayback, dated) | see below | `esri.py` (per-chip tiles, placeholder steps a zoom down) | dev |

All of these except `esri` allow commercial use, keeping chips and sending them to an LLM, with attribution. Not used,
on purpose: Google and Mapbox tiles (their terms forbid image analysis or ML use) and Planet NICFI (ended 2025,
non-commercial).

`esri`: non-commercial AC215 use; revisit before billing. Linus's decision on 30 Oct 2026 for places NAIP never flew,
after advice he got from Harvard legal; Esri's Master Agreement restricts downloading Data, so it stays behind
`AGENT_CHECK_ESRI` (on in `infra/aws/app/dev.env`, off by default): per-query chips only, never in batches, chips only
in the 24 h chip cache.

## Sentinel-2 details

Element 84 Earth Search STAC (`sentinel-2-l2a`), the `visual` (TCI) COG read with the NAIP windowed read
(`naip.read_rgba`). Cloud cover is only known per 110 km tile, so the least cloudy 5 % bucket wins, then the newest
scene; chips across a tile edge are filled from the next scenes (at most 4). The search window starts on the first of
a month, so chip ids stay the same for a month. Measured 27 Oct 2026: 161 raw requests/s from us-west-2, no rate limit
seen; whole chips through `imagery_chip` on an App VM: 4.9–7.0 chips/s (29 Oct, see "Speed of image checks").

## National orthophoto details

One row per service in `ogc.ORTHO_SOURCES` (name, area, typical GSD, kind, URL, credit, licence). WMS sources in a
national grid (UTM, EPSG:2180) are asked for the chip's bounds in that grid and reprojected; tile sources use the
zoom just finer than the chip, capped at z18 (at most 16 tiles, stepping out for larger chips). Outside a service's
coverage it answers 404, transparent, white or black pixels; these count as no data, so a chip on a border has
coverage below 1 and the router moves on. A WMS that answers with an XML exception is a failed read. Each source
allows 8 requests in flight per process (none publishes a limit; Géoplateforme's WMS allows 40 req/s). Measured
27 Oct 2026: 39–74 raw requests/s from German WMS, 4–18 from WMTS, no throttling in ~18,800 requests; whole Bavarian
chips through `imagery_chip` on an App VM: 4.5–5.2 chips/s at 8 requests in flight, 7.2–7.5 at 32 (29 Oct).
`uv run pytest -m network src/tools/tests/test_ogc.py` reads one real chip per source.

## CBERS-4A details

INPE Brazil Data Cube STAC (`CB4A-WPM-PCA-FUSED-1`), the `tci` COG (uint8 RGB, 2 m, UTM, nodata 0) read with the NAIP
windowed read. Items carry no cloud cover and no projection fields, so scenes are read newest first, the CRS comes from
the COG header, and pixels that are bright and grey (every band >= 215, spread <= 30) count as cloud; clouded parts
are filled from older scenes (at most 4), and a chip still under 90 % sends the router to Sentinel-2. White sand, salt
flats and white roofs are screened out too, so those fall back to Sentinel-2 as well.

## Speed of image checks

Measured 29 Oct 2026 on eg-app-1 (m7i.large, 2 vCPU) inside the dev stack's agents container, through
`imagery_chip` and the harness's vision call (`experiments/imagery-speed/`, raw results in
`s3://earthgrep-ops-094028239533-usw2/logs/app/imgbench/20261029T203223Z/`). 400 m chips at 512 px, random NAIP
points, Haiku 5.5. "chip / LLM" = `AGENT_VISION_CONCURRENCY` / `AGENT_VISION_LLM_CONCURRENCY`, "threads" =
`EARTHGREP_TOOLS_NAIP_READ_THREADS`.

| Setting | Chips/s (alone, 100) | Haiku calls/s (alone) | s per 100 checks | s per 500 checks | run_id |
|---|---|---|---|---|---|
| PNG, chip 8 / LLM 16, threads 16 (before) | 4.2 | 10.4 at 16 | 24.3 | 100.4 | imgbench-e2e-20261029T210442-6d97, -210625-2fb0 |
| PNG, chip 32 / LLM 32, threads 48 | 5.4 | 14.9 at 32 | 22.3 | 82.7 | imgbench-e2e-20261029T210649-9cb9, -210815-e432 |
| JPEG, chip 8 / LLM 16, threads 16 | 4.8 | 10.4 at 16 | – | 76.0 | imgbench-e2e-20261029T211709-6115 |
| JPEG, chip 32 / LLM 32, threads 48 | 6.7 | 14.9 at 32 | – | 55.0 | imgbench-e2e-20261029T211807-1de1 |
| **JPEG, chip 16 / LLM 16, threads 32 (now)** | 6.7 at 32 | 10.4 at 16 | **18.6** | **56.5** | imgbench-e2e-20261029T212054-9dde, -212033-f60e |

- **The chips are the limit, not Haiku.** One job's chips come from one Python process on a 2 vCPU VM; a NAIP chip
  cost ~0.28 CPU-s, a third of it the PNG encode (90 ms; JPEG at quality 85: 1 ms, 58 KB instead of 423 KB). Since
  29 Oct chips are JPEG (`models.encode_rgb`), which roughly halves a chip's CPU; the rest is reading the COG
  windows (range reads + JPEG decode) and the warp.
- **Haiku.** Both API keys have the same limits: 4,000 requests, 2 M input and 400 k output tokens per minute. One
  key does ~10 calls/s at 16 in flight with no 429, and levels off at ~15 calls/s at 32–64 with bursts of 429s
  (14 of 96 at 32, 125 of 192 at 64), far below the per-minute limits, so 16 in flight per job is enough and a
  second key is not needed. A check is ~570 input + 57 output tokens, ~$0.00009. All workers also share
  `CLAUDE_INFLIGHT_LIMIT` (40 calls at once).
- **Per source** (chips alone, 400 m / 2 km, 8–32 in flight): NAIP 3.9–5.4 chips/s, Sentinel-2 4.9–7.0, Bavaria WMS
  4.5–5.2 at 8 per source (7.2–7.5 at 32), all with PNG.
- **AWS's NAIP copy** (`s3://naip-visualization`, us-west-2, requester pays) is no faster than the Azure copy (West
  Europe) from an App VM: 2.3–4.8 vs 3.9–5.4 chips/s on the same points. Same campaigns (same file names), 3-band
  JPEG-in-TIFF COGs, 512 px tiles, overviews to x32; 2024–2025 exist only as MRF in `naip-analytic`. Not used.

## Cluster-tagging sample

`python -m earthgrep_tools tag-sample BUILD_DIR --out tag-sample.parquet` (`tagsample.py`) picks ~40 cells per
cluster for the tagging batch, preferring regions where the router has imagery at <= 2 m (orthophotos, NAIP,
CBERS-4A). A cluster with at least 10 cells and 5 % of its cells in such regions is sampled only there (topped up from
the rest if they hold fewer than 40); other clusters are sampled in proportion to their cells everywhere. Each row
names the router's expected source and GSD. Run it on the search box, where the build is on local disk.
