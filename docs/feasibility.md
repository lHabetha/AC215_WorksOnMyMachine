# Feasibility test results

Recorded from actual runs; scripts in `experiments/first-tests/`. Update as tests are added or rerun.

**How to check any claim here:** run `uv run report.py` in `experiments/first-tests/` and open `out/report.html`. It explains
each test, lists every result with its coordinate, shows a 3 km satellite chip of each location and links it in Google Maps
(satellite) and Google Earth. The interactive maps in `out/` overlay the similarity heatmap on satellite imagery.

## Data access (24 Sep 2026, laptop, home wifi)

- Google's bucket `gs://alphaearth_foundations` is publicly listable but the README says **requester pays**; the Source Cooperative mirror `https://data.source.coop/tge-labs/aef/v1/annual/...` serves identical files over plain HTTPS with no login. Tile index `aef_index.parquet` (78 MB, 302,466 rows = every tile × every year 2017–2025; columns `fid, crs, path, year, utm_zone, utm_*, wgs84_*, geom, location`; geometry column is `geom`; `path` is an `s3://us-west-2.opendata.source.coop/...` URL, mapped 1:1 to `https://data.source.coop/...`).
- COG layout: 8192×8192 px, 64 int8 bands, **1024×1024 px blocks, zstd, band-interleaved**, internal overviews 2/4/8/16/…; overviews are re-normalised means of the child vectors (README), so overview level 8 is a valid 80 m layer.
- Timings over HTTPS: opening a COG ≈ 1.4 s; reading the **whole tile at 1/8 (1024×1024 cells, 64 MB) ≈ 4–7 s**; reading a **32×32 px window at 10 m ≈ 12–20 s** because band interleaving makes any window touch 64 blocks. Consequence for the design: never range-read 10 m data per point; read whole blocks/tiles in batch (ingest) and serve everything else from pooled layers. On-demand 10 m refinement must fetch whole 1024×1024 blocks (≈ 10 km) at a time.
- One tile at 80 m = 1M × 64 float32 = 256 MB in RAM; dot product over it is instant.

## Test 1 — click-to-find-similar within a tile (Topaz Solar Farm, 2024, 80 m)

Query cell at Topaz (35.383, −120.064), tile `2024/10N/xdb1i2tq701ktf5om-0000008192-0000008192`. Note the tile is at the eastern edge of zone 10N and 66 % of it is masked (ocean and zone boundary), so the Carrizo Plain is the only big land area in it.

| threshold | components | cells |
|---|---|---|
| 0.95 | 72 | 572 |
| 0.90 | 11 | 1,770 |
| 0.85 | 11 | 1,961 |
| 0.80 | 12 | 2,054 |
| 0.75 | 59 | 2,280 |
| 0.70 | 254 | 3,190 |

At 0.85 every one of the 11 components is a block of Topaz or California Valley Solar Ranch (sims 0.958–0.988, 5–267 ha each); nothing else in the tile passes until 0.75, where the count explodes. **Pass**: solar farms form a tight cluster (> 0.8) separated from the rest of the landscape by a clear gap. To see false-positive classes we need a tile with more land (rerun with `--lat 34.20 --lon -119.18` for Oxnard greenhouses, or the zone 11N tile east of Topaz).

## Test 2 — does a single click transfer 200–700 km? (2024, 80 m, threshold 0.85)

Same Topaz vector scored against the tiles containing six large solar farms in other UTM zones (coordinates `[verify]`, 1.5 km search radius).

| target | single-click best sim | rank at 0.85 | 6-seed prototype best sim | rank at 0.85 (components in tile) |
|---|---|---|---|---|
| Solar Star, Rosamond CA | 0.819 | – | 0.874 | 15 / 116 |
| Edwards & Sanborn, Mojave CA | 0.769 | – | 0.803 | – / 49 |
| Desert Sunlight, Desert Center CA | 0.732 | – | 0.888 | 3 / 93 |
| Copper Mountain, Boulder City NV | 0.854 | 1 / 3 | 0.950 | 1 / 134 |
| Mesquite Solar, Arlington AZ | 0.797 | – | 0.934 | 1 / 313 |
| Agua Caliente, Dateland AZ | 0.759 | – | 0.896 | 3 / 112 |

- **A single click does not transfer**: at 0.85 only one of six distant farms is found; the raw similarity to a farm in a different desert is 0.73–0.85. This is the cross-region effect from the literature, now measured on our data.
- **A handful of seeds mostly fixes recall**: with the normalised mean of Topaz plus the five other farms (leave-one-out), four of six land in the top 3 of their tile at 0.89–0.95. But the number of components above 0.85 per tile rises from 0–23 to 49–313, so precision needs negatives, i.e. the logistic-regression probe with nationwide positives and random/hard negatives, not a prototype. That is the design already in `docs/CONTEXT.md` §5.5; test 2 is the evidence for it.
- Checked against Esri imagery chips (24 Sep): the "Solar Star" coordinate (34.8253, −118.3956) sits on a bare field between several Antelope Valley solar farms, and the "Edwards & Sanborn" coordinate (35.03, −118.03) is desert scrub about 1 km east of a small array; the real Edwards & Sanborn site is elsewhere. Both are coordinate errors on our side. The prototype's best cells (34.8343, −118.3959 and 35.0234, −118.0221) are on panels. Even so, genuine panels in Antelope Valley reach only 0.82 from the single Topaz vector, which confirms the transfer problem. Replace all targets with EIA-860 coordinates.

## Test 3 — annual drift at 10 m, 2017–2025 (32×32 px windows, mean vector)

| point | year-over-year cosine range | cosine 2025 vs 2017 | note |
|---|---|---|---|
| Topaz Solar Farm (stable since 2014) | 0.91–0.98 | 0.87 | stable site still drifts ~0.1 over 8 years |
| "Edwards & Sanborn" guess (35.03, −118.03) | 0.89–0.98 | 0.91 | sim to Topaz ≈ 0.5–0.6 in every year; the chip shows desert scrub, not panels ⇒ **coordinate wrong, construction test inconclusive** |
| Carrizo Plain grassland | 0.82–0.95 | 0.78 | weather alone moves a grassland cell by up to 0.18 in one year (2021, 2025 dry) |
| Irrigated field near Wasco | 0.82–0.99 | 0.80 | one step of 0.18 in 2023 (crop change / wet year) |

**Takeaway**: the noise floor for "no construction" is a year-over-year cosine of about 0.8–0.95, so a change query on raw vector distance alone will flag drought years and crop rotations. Change must be defined on concept scores (high in year B, low in year A), and validated against EIA commissioning dates; the raw-distance signal is a filter, not the answer. Rerun with a farm whose EIA operating year is 2021–2023 and correct coordinates.

## Test 4 — 8-seed solar search over 117 tiles, no threshold (2024, 80 m)

Full write-up with chips, links and plots: `experiments/first-tests/out/test4_report.html` (run `uv run report4.py`).

Setup: 8 utility-scale solar farms, one 80 m cell each, confirmed on imagery (Topaz, CVSR, Antelope Valley, a small array near Edwards AFB,
Desert Sunlight, Copper Mountain NV, Mesquite AZ, Agua Caliente AZ). Search box lon −121.5..−110.5, lat 32..37.5: 117 tiles, 93.4 million
unmasked 80 m cells (≈ 598,000 km²), read in 9 minutes over HTTPS. Cells within 1 km of a seed excluded; hits made distinct by greedy
1 km non-maximum suppression; no threshold, top 20 kept.

| method | top-20 outcome (every chip checked by eye) |
|---|---|
| A: cosine to mean of 8 seed vectors | 19 solar, 1 false positive (freeway shoulder + power line, score 0.933). Of the 19: 7 on the seeds' own complexes (1–4 km away), 12 unseeded farms (Primm NV ×3, Moapa NV ×4, Blythe CA, Gila Bend AZ, Antelope Valley ×2, Buckeye AZ). Scores 0.928–0.959. |
| B: mean of 8 per-seed cosines | identical ranking to A (mathematically the same; verified: same top-200 in the same order). |
| C: max of 8 per-seed cosines | all 20 on the seed farms themselves (1.0–3.1 km from a seed); curve stays > 0.94 to rank 200. Not useful for discovery. |

Seed-to-seed cosines: Topaz–CVSR 0.97; coastal CA vs desert farms 0.68–0.81; desert farms among themselves 0.88–0.95. The mean vector is
desert-leaning (6 of 8 seeds) and no hit lies in the Carrizo Plain or Central Valley.

Takeaways: averaging a handful of confirmed seeds finds unseeded solar farms hundreds of km away at the top of a 93-million-cell ranking;
the one false positive scores inside the true-hit range, so negatives (a trained probe) are needed rather than a score cut; the exclusion
should be the whole seed object rather than a 1 km disc; next is seeding from OSM polygons and measuring precision against OSM instead of by eye.

## Test 5 — object-level 8-seed search, seed farms excluded, top 30, leave-one-out (2024, 80 m)

Full write-up: `docs/reports/2026-09-24-test5-seed-objects.html` (source `experiments/first-tests/test5_seed_objects.py`, `report5.py`).

Same 8 seeds and 117-tile box as test 4. Score = cosine to the normalised mean seed vector. Seed farms excluded as objects (cells ≥ 0.85 to the
seed's own vector, 500 m gap bridging, 1 km pad). Hits ranked as objects (cells within 0.05 of the best cell, same bridging, 1 km pad), no threshold.
93.3 million cells outside the seed farms; run time 10 min.

- Seed objects: 734–1,304 ha for the big farms (known 800–1,900 ha); Topaz and CVSR merged into one object; the 50 ha Edwards array grew to 2,277 ha of
  desert because its 80 m seed cell is half scrub. Bad seed at this resolution.
- Top 30: **12 solar farms, 18 false positives**; ranks 1–11 hold 10 solar; ranks 12–30 hold 2. No hit on a seed farm (nearest 5.9 km, a different farm).
  False positives are freeway/highway corridors in desert (8), roads through farmland (4), an airport apron, a small airfield, a racetrack, a suburb edge,
  an urban block, a parking lot. Max/mean score and area do not separate them from true hits below ~0.92.
- Leave-one-out: desert farms found at ranks 6–35 by the other seven; coastal-Californian farms at ranks 185–227; the Edwards array at 1,842.
- 0.0009 % of cells (≈ 850 cells) score above object #30: the candidate band is tiny; the problem is precision inside it, not recall of the band.
- Versus test 4: 7 distinct unseeded farms + 7 seed re-hits + 1 FP in the top 20 → 12 distinct unseeded farms in the top 30 and the FP band exposed.

Takeaways: object ranking + full seed exclusion is the right output format; the mean-vector query has a hard ceiling around rank 10–12 in this region
because bright flat hard surfaces score like desert solar; the false positives are consistent and learnable → next test is a logistic-regression probe
with these as hard negatives, then OSM-seeded, OSM-evaluated runs across regions.

## Test 6 — airports from 50 OpenStreetMap seeds, searched over the contiguous US (2024, 80 m)

Full write-up: `docs/reports/2026-09-24-test6-osm-airports.html` (source `experiments/first-osm-tests/`).

- OSM: 16,009 `aeroway=aerodrome` features in the CONUS box via Overpass (5°×5° chunks, `out center tags`; the server was overloaded and needed
  retries/splitting for an hour; asking for `bb` always times out). Outlines for 226 shortlisted airports via the main OSM API (`/way/{id}/full.json`, 0.5 s each).
  50 seeds picked automatically on a 7×7 grid (largest IATA airport per bin + mid-size ICAO-only in every second bin, US outline only, ≥ 0.5 km²).
- Three seed strategies (centroid cell / outline mean / outline core) all give median leave-one-out rank 3–4 within the seed's tile; the centroid cell was used.
  Airports are much less cohesive than desert solar farms: seed-to-seed cosine 0.37–0.40 (vs 0.88–0.95), 0.62 on average to the mean vector.
- Run: 1,532 tiles, 1.34 billion cells, 70 min with 3 parallel readers, checkpointed; 3,000 objects kept; matched to all OSM aerodromes within 3 km.
- **Top 30 by eye: 19 airports, 2 borderline, 9 false positives** (factory lots, warehouse lots, highway corridors, suburban commercial strips, farmland roads).
  OSM match rate 70 % @30, 56 % @100, 45 % @300, 36 % @1,000, 28 % @3,000. Recall of the 1,865 non-seed IATA airports: 2 % @100, 11 % @1,000, 21 % @3,000.
- **All top-300 objects lie east of −100° longitude** although the seeds cover the whole country: the mean vector encodes the humid-temperate, mown-grass
  surroundings more than the airport. Per-region prototypes or a probe with same-region negatives is needed; a single mean vector per concept does not scale
  to a country for concepts whose cells are mostly context.

## Test 7 — ANN index vs exact search at 80 m (2024; California sweep, CONUS build) — 10–11 Oct 2026

Code: `src/ingest`, `src/index`, `src/eval` (`python -m earthgrep_eval ann`). Raw results: `data/runs/<run_id>/results.json`; reports copied to `docs/reports/2026-10-11-test7-ann-{california,conus}.md`. Machine: MacBook Pro M1 Max, 10 cores, 64 GB RAM, internal SSD.

**Data**
- Ingest of CONUS 2024 at l320 and l80: 1,924 tiles touching the CONUS bounding box, 3,832 tile-levels.
  - 0 failures, 43 min with 8 parallel HTTPS readers.
  - l80 is 120 GB on disk with 1,633,779,135 valid cells; l320 is 7.5 GB.
  - The CONUS polygon used in test 6 gave fewer tiles (1,532); the bounding box adds parts of Canada and Mexico.
- **Grid alignment (D6).** Tile origins satisfy `(west − 160) % 640 == 0` and `north % 640 == 0`; tiles are 81,920 m on an 81,920 m step and never cross their zone's 6° band. On real data, each l80 cell matches the normalised mean of its four l40 children under our grid (cosine median 0.99992, minimum 0.995, 1,998 cells).

**California sweep** (160 tiles, two zones, 123,007,522 valid cells).
- Indexes: one FAISS index per zone, `IVF16384_HNSW32` coarse quantizer, inner product.
- Queries, 113 in total:
  - 7 *prototype* queries: the normalised mean of the 6 test-4 seeds in the box, and the 6 leave-one-out means. Search sends this kind of query.
  - 6 *seed* queries: the single cells under the test-4 seeds.
  - 100 *random* cells.
- Exact top-k is the reference. Each k is a separate search.
- **Correction, 13 Oct.** The first runs located the seeds through tile metadata that wrongly assumed north-up tiles (AEF stores them south-up). So the *prototype* and *seed* queries were really cells at mirrored positions, and means of such cells: diffuse queries, not solar. The PQ32 rows below were re-measured with the correct seeds. The PQ16 and SQ8 rows were not (their indexes were deleted for disk space): their prototype and seed columns describe those diffuse queries, and their random columns are unaffected.

| encoding (re-rank 10×) | size | nprobe | prototype r@100 | seed r@100 | random r@100 | ms, k=100 (p50) |
|---|---|---|---|---|---|---|
| exact brute force | – | – | 1 | 1 | 1 | 2,375 |
| PQ16, no re-rank | 2.8 GB | 128 | (0.29)* | (0.29)* | 0.27 | 5.7 |
| PQ16 | 2.8 GB | 256 | (0.74)* | (0.78)* | 0.71 | 11.8 |
| PQ32, no re-rank | 4.7 GB | 128 | 0.71 | 0.83 | 0.70 | 7.4 |
| **PQ32** | 4.7 GB | 32 / 64 / **128** / 256 | 1.00 / 1.00 / **1.00** / 1.00 | 1.00 / 1.00 / **1.00** / 1.00 | 0.991 / 0.996 / **0.997** / 0.997 | 3.1 / 4.7 / **7.7** / 13.9 |
| SQ8, no re-rank | 8.5 GB | 128 | (0.94)* | (0.97)* | 0.93 | 13.9 |
| SQ8 | 8.5 GB | 256 | (1.00)* | (1.00)* | 1.00 | 26.1 |

\* diffuse queries from mislocated seeds (see the correction above), not solar prototypes.

- Build time per index: 636 s (SQ8) to 1,013 s (PQ32).
- Memory-mapping the PQ32 index (`IO_FLAG_MMAP`) changed peak RAM by +0.8 GB instead of +5.1 GB, at the same latency (11.2 against 12.2 ms).

**What went wrong first, and why it matters**
- **The first benchmark overstated recall@100.** It searched once with k = 1,000 and scored the first 100, which re-ranks 10× more candidates than a real k = 100 request. Measured correctly, recall for the diffuse queries was as low as 0.21, not about 0.9.
- **Random cells hide the problem.** Random cells have tight neighbourhoods. A diffuse query's neighbours are spread over many sites and many IVF lists. Real solar prototypes turned out to be easier (recall 1.00 in California), but diffuse queries such as broad or mixed concepts remain the stress case.
- **The HNSW quantizer's default `efSearch` = 16 capped recall for the diffuse queries at 0.79** for every nprobe up to 1,024. With `efSearch` ≥ 128 it reaches 0.94–0.997. The index now sets it to max(128, nprobe).
- **FAISS's factory enables polysemous training for PQ.** It is useless for our search and took 6 of 6.1 s of training on a small layer. It is now switched off.

**Not a precision result.** This test measures how well the ANN reproduces exact search. Whether the search finds solar farms is test 8. (An earlier chip check of "top hits" here was withdrawn: it looked at mirrored positions.)

**CONUS** (1,924 tiles, 10 zones, 1,633,779,135 valid cells): `IVF16384_HNSW32,PQ32`, 10× re-rank, memory-mapped.
- **Build:** 2.55 h on the laptop (4–5 min of training per zone, then about 4.0 µs per vector added); 60.9 GB for 10 zones.
- **Queries:** 9 prototypes (all 8 test-4 seeds are inside CONUS), 8 seeds, 20 random.

| nprobe | prototype r@100 | seed r@100 | random r@100 |
|---|---|---|---|
| 64 | 0.989 | 0.998 | 0.992 |
| **128** | **0.989** | **0.998** | 0.993 |
| 256 | 0.989 | 0.998 | 0.993 |

(Prototype and seed columns re-measured 13 Oct with the correct seeds; the first run's 0.983–0.998 and 1.000 came from mislocated seeds.)

- **Recall holds at full scale**, slightly above California at the same nprobe: lists are about 3× larger (about 12k vectors against 3.7k).
- **Exact search** over the 120 GB layer takes **85 s per query**: the layer does not fit in RAM, so each query streams it from the SSD.
- **Latency at nprobe 128, page cache warm:** 118 ms p50 with the 10 zones searched one after another, **26 ms p50 / 32 ms p95 with zones in parallel threads** (now the default). Re-ranking costs about 0 ms of that.
  - The benchmark run itself showed 0.47–0.84 s, because its exact scans had just pushed the index out of the page cache.
  - On this 64 GB machine, varied queries over the whole country will page parts of the 61 GB index back in. A server with ≥ 96 GB of RAM keeps it resident.

Takeaways (recorded as D3 in `docs/decisions.md`):
- **l80 works as the ANN tier on one machine:** recall@100 ≥ 0.99 for seed cells and random cells, and 0.989 for seed prototypes, in tens of milliseconds, about 3,000× faster than exact.
- **Re-ranking from the int8 layer is what makes PQ32 accurate**, and memory-mapping is what makes it fit.
- **l40 is not tested.** It has 4× the vectors: about 245 GB of PQ32 and about 10 h to build on this laptop [calc], so it needs a VM.
- **A coarse l320 pass is not needed for kNN** at these latencies.

## Test 8 — solar search vs USPVDB: mean-of-seeds baseline, held-out states (2024, 80 m) — 12–13 Oct 2026

Code: `python -m earthgrep_labels registry --name uspvdb`, `python -m earthgrep_eval registry --concept solar_farm --states TX NC CO CA`. Protocol: `docs/decisions.md` D11. Report: `docs/reports/2026-10-13-test8-solar-baseline-uspvdb.md`.

**Setup**
- **Query:** the normalised mean of the 8 test-4 seed cells (CA, NV, AZ).
- **Scoring:** every 80 m cell of each state is scored exactly. Objects are grown as in tests 5–6 and ranked by peak score.
- **Truth:** USPVDB v4.0 facilities operating before 2024, with footprints buffered by one cell.
- **Don't-care:** 2024–2025 facilities and the seed facilities.
- **States:** TX, NC and CO are held out (no seeds there). CA is a reference only: the seeds come from its region, though the seed sites themselves are excluded.

| state | true sites | P@10 | P@30 | P@100 | R@n | R@3n | capacity R@3n | R@3n for sites > 100 ha |
|---|---|---|---|---|---|---|---|---|
| CA (reference) | 801 | 0.70 | 0.50 | 0.40 | 0.27 | 0.39 | 0.72 | 0.74 (102 sites) |
| TX (held out) | 145 | 0.20 | 0.10 | 0.04 | 0.03 | 0.06 | 0.04 | 0.04 (81) |
| NC (held out) | 751 | 0.00 | 0.03 | 0.04 | 0.05 | 0.14 | 0.25 | 0.29 (28) |
| CO (held out) | 144 | 0.20 | 0.07 | 0.05 | 0.03 | 0.08 | 0.23 | 0.22 (9) |

**What the chips show** (first 8 false positives per state, Esri imagery, checked 13 Oct)
- **CA:** 2 of 8 show real panel arrays that USPVDB does not list: a small array in a town near Bakersfield (35.3457, −119.01293) and arrays beside hangars (35.49923, −119.18343). The other 6 are a canal and fields, a highway interchange, a race track, a prison, a distribution centre and a town edge: the bright hard-surface false positives of test 5.
- **TX:** all 8 are West Texas landscape: oil-field pads, scrub, a centre-pivot field, mountains. None is solar.

**Reading**
- **Inside the seeds' region, a mean of seeds is a usable baseline.** It finds most large sites: 74% of CA sites over 100 ha, and 72% of capacity, by rank 3n.
- **Held out, it fails.** P@100 is 0.04–0.05 and recall is under 0.15. The desert-solar prototype mostly finds desert. This repeats the transfer failures of tests 2 and 6 on a country-scale registry.
- **This is the number the probe has to beat.** It confirms the MS1 design: probes with negatives from the same region, and per-region evaluation.
- **Registry gaps are real but do not explain the failure.** About a quarter of the checked CA false positives are unregistered panels; none of the TX ones are.

**A bug found on the way.** The first run gave P@100 = 0.05 even in CA. Checking it showed that AEF tiles are stored south-up (positive y pixel size), while our layer metadata assumed north-up. Every pixel-to-coordinate conversion was mirrored and shifted by one tile, including the seed lookup, so the seeds were wrong cells (0.58–0.74 against their own mean). Fixed in PR #2: the metadata now stores the real transform, and tests cover both orientations. The numbers above are from after the fix.

## Test 9 — solar probe vs USPVDB on held-out states (2024, 80 m) — 13 Oct 2026

Code: `python -m earthgrep_probes train --concept solar_farm`, then `python -m earthgrep_eval registry --concept solar_farm --probe solar_farm --states TX NC CO CA`. Training protocol: `docs/decisions.md` D16; evaluation protocol: D11, identical to test 8. Probe `solar_farm@ef56cda340`. Report: `docs/reports/2026-10-13-test9-solar-probe-uspvdb.md`.

**Training**
- **States:** 43 training states (1,281 tiles), validation GA and NM, test TX, NC and CO.
- **Samples:** 43,556 positive cells from 3,430 sites, 195,904 random negatives, and 119,061 hard negatives mined with the round-1 model.
- **Model:** C = 0.1. Training took 8.5 min on the laptop.
- **Cross-validation (state-grouped average precision):** 0.97 against random negatives, **0.46 once the hard negatives are added**. A linear probe on the 64 numbers separates solar from typical land easily, but not from its look-alikes.

**Held-out results** (same protocol as test 8; baseline = mean of 8 seeds). **Revised in test 11:** under the stricter peak-cell criterion (D18) these are NC 0.31, TX 0.22, CO 0.06; the objects behind them are regions of thousands of hectares.

| state | true sites | P@10 | P@100 | R@n | R@3n | capacity R@3n | baseline P@100 | baseline R@3n |
|---|---|---|---|---|---|---|---|---|
| NC | 751 | **1.00** | **0.76** | 0.92 | 0.92 | 0.97 | 0.04 | 0.14 |
| TX | 145 | 0.80 | 0.32 | 0.31 | 0.42 | 0.51 | 0.04 | 0.06 |
| CO | 144 | 0.30 | 0.17 | 0.43 | 0.63 | 0.85 | 0.05 | 0.08 |
| CA (training state) | 804 | 1.00 | 0.71 | 0.69 | 0.69 | 0.96 | (0.40, seed region) | |

Validation states (threshold choice only): GA P@100 0.29, R@3n 0.69; NM P@100 0.09, R@3n 0.26.

**What the chips show** (first 8 false positives, Esri imagery, checked 13 Oct)
- **TX:** 1 of 8 is a real panel array 6 km from the nearest USPVDB site (29.22892, −95.96809), i.e. a registry miss. The rest are ploughed Gulf Coast fields, centre pivots, a desert wash, rural plots, and a lot with rows of white roofs.
- **CO:** all 8 are farmland: fields, centre pivots, rural plots.

**Reading**
- **The probe is the step MS1 predicted.** Against the same held-out states, P@100 rises from 0.04–0.05 to 0.17–0.76 and R@3n from 0.06–0.14 to 0.42–0.92.
- **NC almost meets the MS1 target** (P@k ≥ 0.8 with k = min(100, n): 0.76). TX (0.32) and CO (0.17) do not.
- **The remaining false positives are mostly farmland.** Many solar sites are built on former fields, and a linear probe confuses the two (cross-validation AP 0.46 against hard negatives).
- **Counting does not work yet.** The threshold chosen on GA + NM (0.9946: only the top 5 validation objects reach 0.8 precision) is reached by no test-state object, so the count criterion (within 20% of the registry) cannot be met with this calibration.
- **Recall is slightly optimistic.** An object can touch several neighbouring small sites (gaps up to 500 m are bridged), which helps recall in NC with its dense small sites.

**Next**
- **Separate fields from panels.** Options: a non-linear model, neighbourhood context (cell statistics at 40 m and 320 m), and explicit farmland negatives from OSM `landuse=farmland`.
- **Fix calibration for counts:** per-region thresholds, or isotonic calibration on more validation states.
- **Per-region probes**, as in the MS1 change notes.

## Test 10 — OpenStreetMap as a second truth set: how much of the error is registry gaps? (2024, 80 m) — 13 Oct 2026

Code: `python -m earthgrep_labels osm --states TX NC CO` (Geofabrik state extracts, pyosmium), then `python -m earthgrep_eval registry ... --truth osm|union`. Protocol: D11 plus its truth options. Report of the probe against the union: `docs/reports/2026-10-13-test10-solar-probe-union.md`.

**OSM solar sites**
- **Kept:** `power=plant` + `plant:source=solar`, and non-rooftop `power=generator` + `generator:source=solar` areas. Areas within 100 m are grouped into one site, and sites under 0.5 ha are dropped.
- **Why grouping matters:** Texas has 214,968 solar areas, because many mappers draw every panel row separately. Without grouping, one registered site matched a median of 2 OSM pieces (up to 33). With it, the median is 1 (up to 12).

| state | OSM sites | USPVDB sites also in OSM | OSM sites also in USPVDB | OSM-only sites |
|---|---|---|---|---|
| TX | 274 | 93% | 70% | 82 |
| NC | 755 | 97% | 93% | 56 |
| CO | 183 | 85% | 60% | 73 |

The large OSM-only sites in Texas are mostly new or undated: of the 42 over 20 ha, 14 have a `start_date` of 2024–2026 (don't-care in the evaluation) and 27 have none.

**Results on the held-out states** (union = all USPVDB sites + OSM-only sites):

| query, state | P@100 vs USPVDB | vs OSM | vs union | R@3n vs USPVDB | vs OSM | vs union |
|---|---|---|---|---|---|---|
| probe, NC | 0.76 | 0.78 | 0.78 | 0.92 | 0.89 | 0.90 |
| probe, TX | 0.32 | 0.36 | 0.37 | 0.42 | 0.41 | 0.38 |
| probe, CO | 0.17 | 0.17 | 0.17 | 0.63 | 0.42 | 0.51 |
| baseline, NC | 0.04 | 0.04 | 0.04 | 0.14 | 0.14 | 0.14 |
| baseline, TX | 0.04 | 0.07 | 0.07 | 0.06 | 0.09 | 0.06 |
| baseline, CO | 0.05 | 0.05 | 0.05 | 0.08 | 0.10 | 0.11 |

**Reading**
- **Registry gaps explain little of the error.** Counting OSM-only solar as correct raises the probe's P@100 by 0.05 in TX (5 of 68 false positives were real, unregistered solar), by 0.02 in NC, and not at all in CO. The farmland confusion from test 9 is real, not a labelling artefact.
- **OSM and USPVDB agree** on most large sites (85–97% of registry sites are in OSM). OSM adds small and new sites.
- **The probe's ranking holds on an independent truth set:** NC P@100 0.78 against OSM.
- **CO recall drops against OSM** (0.63 → 0.42), because Colorado's OSM-only sites are mostly small arrays that the 80 m probe misses. Small sites remain the weak spot at 80 m (test 9 size breakdown).
- **Caveats:**
  - OSM completeness varies by state.
  - Mapping dates are not build dates; undated OSM sites count as true.
  - Data © OpenStreetMap contributors (ODbL).

## Test 11 — multi-scale features and an MLP probe; a stricter evaluation; seed repeats and ensembles (2024, 80 m) — 13–14 Oct 2026

Code: `python -m earthgrep_probes train --concept solar_farm --features ... --model logistic|mlp`, then `python -m earthgrep_eval registry --concept solar_farm --states GA NM TX NC CO --probe <probe.json>`. Mechanism: `docs/decisions.md` D17; scoring and strict criterion: D18. States and samples as in test 9: 43 training states, validation GA + NM, test TX, NC, CO, 43,556 positive cells from 3,430 sites. Reports: `docs/reports/2026-10-14-test11-solar-mlp-l80.md` (C) and `docs/reports/2026-10-14-test11-solar-mlp-context.md` (B).

**Runs**

| probe | features | model | CV AP, hard negatives | training time |
|---|---|---|---|---|
| test 9 (`ef56cda340`) | `l80` | logistic | 0.46 | 8.5 min |
| A (`9137ae6d42`) | `l80` `l320` `n3` | logistic | 0.44 | 4.0 h* |
| B (`aa7848267d`) | `l80` `l320` `n3` | MLP, 64 hidden | 0.81 | 69 min |
| C (`f70fce186f`) | `l80` | MLP, 64 hidden | 0.82 | 14 min |

CV AP uses 5 state-grouped folds for the logistic models and 3 for the MLPs. \* A ran while the l40 download for the evaluation states used the disk and network.

`l40sd` (40 m texture) is not in phase 1: 40 m data exists only for the evaluation states (D17).

**Two evaluation problems found** (fixed in D18, so all numbers below are re-run)
- **Saturation:** the MLP probes reach probabilities that round to 1.0 in float32, so hundreds of objects tied at the top (740 in TX for B). Scores are now logits. The linear probes are unaffected: their numbers did not change.
- **Giant objects:** test 9's top-100 objects have a median area of 11,000 ha in TX and 2,600 ha in NC, much larger than a solar site. D11 counts an object as correct if any cell touches a footprint, so a region-sized object scores by chance in a solar-dense state. The **strict** criterion counts an object only if its **peak cell** lies in a footprint.

**Held-out results, strict** (P@100 / R@3n; in brackets the D11 "any cell" P@100; median area of the top 100 objects)

| probe | TX (145 sites) | NC (751) | CO (144) | median ha TX / NC / CO |
|---|---|---|---|---|
| baseline: mean of 8 seeds | 0.03 / 0.03 (0.04) | 0.03 / 0.08 (0.04) | 0.03 / 0.05 (0.05) | 17 / 9 / 20 |
| test 9: logistic `l80` | 0.22 / 0.22 (0.32) | 0.31 / 0.14 (0.76) | 0.06 / 0.08 (0.17) | 11,104 / 2,591 / 10,756 |
| A: logistic + context | 0.22 / 0.20 (0.34) | 0.60 / 0.22 (0.83) | 0.01 / 0.04 (0.20) | 6,206 / 1,111 / 1,624 |
| B: MLP + context | 0.08 / 0.10 (0.17) | 0.77 / 0.55 (0.82) | 0.08 / 0.06 (0.09) | 14,010 / 53 / 11 |
| **C: MLP `l80`** | **0.28 / 0.31** (0.37) | **0.89 / 0.65** (0.93) | 0.07 / 0.10 (0.11) | 1,605 / 22 / 13 |

Strict P@10 for C: TX 0.8, NC 1.0, CO 0.1. Validation states, strict P@100: C GA 0.55, NM 0.08; test 9 GA 0.16, NM 0.00.

**Reading**
- **Test 9 overstated the probe.** Under the strict criterion its NC P@100 is 0.31, not 0.76, and CO is 0.06. Its objects are farming regions that happen to contain solar sites. The baseline is barely affected: its objects are small.
- **The MLP on the cell's own 64 numbers (C) is the best probe.** Strict NC P@100 is 0.89 with objects of about 22 ha, which meets the MS1 target (P@k ≥ 0.8) in one held-out state under the stricter rule. TX improves from 0.22 to 0.28.
- **Context features did not help.** With the logistic model they raise NC (0.31 → 0.60) but lose CO. With the MLP they break TX: B's ten top objects are all false, 9,000–29,000 ha regions around 27–29° N, 97.6–98.2° W with logits up to 39. The MLP extrapolates far beyond its training data on the 320 m surroundings of a region it never saw. Not yet checked by eye.
- **Colorado and New Mexico remain unsolved.** Strict P@100 is at most 0.08 in CO and 0.16 in NM for every probe. Most CO sites are small (82 of 144 under 5 ha), and strict recall for them is low at 80 m. This is where finer data (`l40`, `l20`) should help.
- **Counting still does not work.** C's threshold re-chosen on GA + NM (logit 14.5, validation precision 0.82) is passed by 63 TX objects (26 correct; 145 sites), 56 NC objects (54 correct; 751 sites) and 1 CO object.
- **Caveats:**
  - false positives under the strict criterion are not yet checked by eye (the report chips list the D11 false positives);
  - one training run per configuration, no seeds varied;
  - TX and CO are single states, and their results vary much more between probes than NC's.

**Phase 2: 40 m texture (`l40sd`) and seed repeats** (14 Oct)

l40 is now stored for all CONUS tiles that touch a state used in training, validation or test (about 390 GB in total). Run D adds `l40sd` to C's MLP. Each configuration was trained with three seeds; the seed changes sampling and MLP initialisation. Strict P@100 (seeds 0 / 1 / 2) and the mean strict R@3n:

| probe | GA | NM | TX | NC | CO | training time |
|---|---|---|---|---|---|---|
| C: MLP `l80` | 0.55 / 0.55 / 0.51 | 0.08 / 0.16 / 0.16 | 0.28 / 0.30 / 0.21 | 0.89 / 0.91 / 0.78 | 0.07 / 0.08 / 0.08 | 14 min |
| D: MLP `l80` `l40sd` | 0.46 / 0.44 / 0.50 | 0.22 / 0.20 / 0.14 | 0.11 / 0.30 / 0.30 | 0.89 / 0.82 / 0.86 | 0.07 / 0.14 / 0.06 | 89 min |
| mean strict R@3n, C → D | 0.51 → 0.49 | 0.24 → 0.30 | 0.32 → 0.32 | 0.62 → 0.60 | 0.12 → 0.14 | |

- **Seed-to-seed spread is as large as the differences between configurations.** NC ranges from 0.78 to 0.91 for the same configuration, and TX from 0.11 to 0.30. Single runs, including phase 1, cannot rank configurations within about ±0.1.
- **40 m texture does not help measurably.** D is a little better in NM (arid, validation) and a little worse in GA. TX, NC and CO are the same within the spread. Small sites in CO are still missed: mean strict R@3n is 0.14.
- **D seed 0's TX collapse was one run.** Its top TX false positives are 12,000–19,000 ha regions in South Texas around 28° N, 98° W: brush, rangeland and fields with scattered bright rectangular pads, possibly oil and gas well pads [verify]. B (one seed) failed in the same area. The other two D seeds reach 0.30 there.
- **Default: C**, an MLP on `l80`. It needs no 40 m data and trains 6× faster. The 40 m layer stays on disk for a finer ANN or fine tier (D3), but probes do not need it.
- **Next:**
  - average the logits of several seeds (an ensemble) to cut the spread (done: phase 3);
  - evaluate on more held-out states, since three test states are too few to rank configurations;
  - regional robustness, so that CO and NM reach the TX level.

**Phase 3: seed ensembles** (14 Oct)

`python -m earthgrep_probes ensemble --probes <3 probe.json>` averages the members' logits (`model.type = "ensemble"` in `probe.json`, numpy only) and re-chooses the threshold on GA + NM. There is no retraining: the ensembles reuse the three seeds above. C ensemble `5cb6c842db`, D ensemble `1faa509c6c`. Strict P@100 / R@3n, with the best single seed in brackets:

| probe | GA | NM | TX | NC | CO |
|---|---|---|---|---|---|
| C ensemble (`l80`) | **0.58** / 0.59 (0.55) | 0.19 / 0.30 (0.16) | **0.36** / 0.38 (0.30) | 0.90 / 0.68 (0.91) | 0.08 / 0.13 (0.08) |
| D ensemble (`l80` `l40sd`) | 0.53 / 0.58 (0.50) | **0.26** / 0.39 (0.22) | 0.30 / 0.39 (0.30) | **0.94** / 0.66 (0.89) | **0.14** / 0.24 (0.14) |

Strict P@10 for the C ensemble: GA 1.0, TX 0.8, NC 1.0, CO 0.3.

- **Ensembling helps.** Each ensemble matches or beats its best single seed in every state but one (C in NC, 0.90 against 0.91). For C, the median top-100 object in TX is 660 ha, against 440–1,600 ha for the single seeds.
- **C and D are even on average** (mean test P@100 0.45 against 0.46). C is better in TX and GA. D is better in the arid and small-site states: NM, and CO, where strict recall at 3n roughly doubles from 0.13 to 0.24. This is the first sign that 40 m texture helps small sites, but it is one ensemble per configuration.
- **Counting is closer but still off.** At the ensemble threshold, C keeps 134 TX objects (43 correct; 145 sites), 147 NC objects (138 correct; 751 sites) and 1 CO object. Precision above the threshold holds in NC (0.94) but not in TX (0.32): the GA + NM threshold does not transfer.
- **Default: the C ensemble** (3 × 14 min of training, no 40 m data). Use the D ensemble where small or arid sites matter and the 40 m layer is available.

**Next (from phase 1)**
- **Make C the default probe model** (MLP on `l80`) and check its strict false positives by eye.
- **40 m for small sites:** an MLP on `l80` + `l40sd`, or a probe on `l40` cells directly. Training needs l40 for the 43 training states: stream it each run (about 660 GB of transfer, 3–4 h) or store it once (about 330 GB).
- **Regional robustness:** TX and CO are what fail. Options: more arid training sites, per-region probes, and OSM farmland or rangeland negatives.
- **Object growing for display:** cap object size or use a fixed floor, so a hit on the map is a site and not a region (D18, open).

## Test 12 — OSM-trained linear probe answered through the ANN (2024, 80 m) — 14 Oct 2026

Question: can a concept be found by taking positive examples from OpenStreetMap, turning them into one query vector, and searching the FAISS index? Test 8 measured the plain version (the mean of a few seed vectors: strict P@100 0.03). Here the query vector is a linear probe's weight vector, learned from OSM sites against random and hard negatives. A linear probe ranks cells by x · w, an inner product, so `w/|w|` is an ordinary query for the index.

Code: `python -m earthgrep_labels osm --states ...` (Geofabrik, 48 states, about 11 GB of extracts); `python -m earthgrep_probes train --labels osm --model logistic [--osm-undated dont-care] [--min-site-ha 2]`; `python -m earthgrep_eval registry ... --ann K --ann-nprobe N --ann-recall`. States, sampling and object protocol as in test 9; strict criterion as in D18.

**OSM labels for training**
- **Sites:** 7,160 sites in the 45 new states. Training uses 4,884 sites (USPVDB: 3,430). 31% are under 2 ha (USPVDB: 11%), and 48% have no `start_date`.
- **Outlines:** OSM often maps every panel row (2.3 M vertices in total, 306 k for one site), and buffering them ran out of memory. Training closes gaps under 40 m and simplifies outlines to 10 m, leaving 151 k vertices. Peak memory is then 18 GB.
- **Undated sites:** count as operating by default. A 2025–26 build mapped without a date then becomes a positive that looks like a field in 2024.

**Exact scan** (strict P@100, D11 "any cell" P@100 in brackets; truth USPVDB)

| probe | TX | NC | CO |
|---|---|---|---|
| mean of 8 seeds (test 8) | 0.03 (0.04) | 0.03 (0.04) | 0.03 (0.05) |
| linear, OSM, all sites | 0.15 (0.22) | 0.11 (0.69) | 0.01 (0.15) |
| linear, OSM, sites ≥ 2 ha | 0.15 (0.21) | 0.12 (0.71) | 0.00 (0.15) |
| linear, OSM, dated sites only (2,818) | 0.15 (0.21) | 0.19 (0.79) | 0.01 (0.15) |
| linear, USPVDB (test 9) | 0.22 (0.32) | 0.31 (0.76) | 0.06 (0.17) |
| MLP ensemble, USPVDB (test 11) | 0.36 | 0.90 | 0.08 |

Scored against OSM truth instead of USPVDB, the first OSM probe gives nearly the same strict numbers (TX 0.17, NC 0.10, CO 0.02).

**Through the ANN** (the national top K cells of the FAISS index, `IVF16384_HNSW32,PQ32`; every other cell is unscored)

| query | K | nprobe | ANN time | exact-scan time | recall of exact top 1,000 / 100 k / K | strict P@100 TX / NC / CO |
|---|---|---|---|---|---|---|
| USPVDB linear | 100 k | 128 | 15 s | 91 s | 0.96 / 0.91 / 0.91 | 0.34 / 0.21 / no cells |
| USPVDB linear | 1 M | 128 | 83 s | 110 s | 0.96 / 0.91 / 0.78 | 0.28 / 0.19 / no cells |
| USPVDB linear | 1 M | 512 | 91 s | 104 s | 0.99 / 0.99 / 0.92 | 0.28 / 0.30 / no cells |
| USPVDB linear | 5 M | 512 (re-rank 2) | 107 s | 132 s | 0.99 / 0.99 / 0.85 | 0.26 / 0.30 / 0.08 |
| OSM linear, all sites | 1 M | 512 | 85 s | 93 s | 1.00 / 0.98 / 0.95 | 0.17 / 0.04 / no cells |
| OSM linear, dated only | 1 M | 512 | 83 s | 93 s | 1.00 / 0.98 / 0.96 | 0.20 / 0.11 / no cells |

The exact-scan time is one pass over all 1.9 billion CONUS cells at 80 m, for the recall measurement.

**Reading**
- **Learning the query vector works; averaging does not.** A linear probe from OSM labels is 4–6× better than the mean of seeds in TX and NC (strict 0.15–0.19 against 0.03) and is a drop-in ANN query.
- **OSM labels are worse than the registry's, partly because of dates.** Dropping undated sites raises NC from 0.11 to 0.19; dropping sites under 2 ha does nothing. The OSM probe's objects contain solar (D11 numbers close to test 9's), but their peaks often lie beside the panels. One untested explanation: OSM `power=plant` outlines often enclose the whole fenced plant, not the arrays.
- **The ANN reproduces the exact ranking** at nprobe 512: 99–100% of the top 1,000 cells, 98–99% of the top 100,000, and 92–96% of the top million. At nprobe 128, recall stalls at about 0.91.
- **For a whole-category search the ANN saves little time.** A useful national result needs about a million cells, and finding them takes 83–107 s against 93–132 s for an exact scan of every cell with a linear probe. The ANN pays off for small K: 15 s for 100 k cells, and milliseconds for k ≤ 1,000 (test 7).
- **A national top K starves states with weak scores.** Colorado gets no cell in the national top million for any probe and appears only at K = 5 M; NC's share depends on the probe. "Solar farms in Colorado" needs the search restricted to the region (a FAISS ID selector or per-region indexes), not a bigger K.
- **Small objects come for free.** Objects can only grow from returned cells, so they stay near site size (median 1–90 ha at K ≤ 1 M, against thousands of hectares for the exact scan), and strict precision in TX is as good as or better than the exact scan's.
- **Caveats:** one training run per configuration (test 11 found ±0.1 between seeds); ANN results are for national queries scored per state.

**What this means for search**
- **Fixed concepts (solar, airports, …):** precompute the best probe (an MLP ensemble on USPVDB-like labels) as a score layer. That is better than any linear query (NC 0.90 against 0.31) and costs one scan per concept and year.
- **New concepts from OSM tags:** fit a linear probe on OSM sites with dates, and query the ANN with its weights, restricted to the user's region. It takes minutes instead of an hour, at linear-probe quality. Optionally re-rank the candidates with an MLP fitted on the same labels (not tested).
- **"More like this":** the ANN as it is (tests 1–2, 7).

**Next**
- ~~Region-restricted ANN search~~ (test 13: works at nprobe 2048, but an exact scan of a state is faster).
- An OSM-trained MLP, which tests whether OSM labels can reach the registry probe's quality with the better model.
- OSM outlines: fenced plant area against panel arrays (`power=plant` against `generator:source=solar`).

## Test 13 — region-restricted ANN search (2024, 80 m) — 15 Oct 2026

Question: test 12 found that a national top K leaves out states whose cells score low nationally (Colorado got no cell in the national top million). Does restricting the ANN search to the user's region fix that, and what does it cost?

Code: `FaissIndex.search(q, k, tile_nos)` queries only the UTM zones holding those tiles. Inside each zone, a FAISS ID selector accepts only cells of the region's tiles while the inverted lists are scanned (`ann.region_selector`: one id range per run of consecutive tile numbers, OR-ed). Evaluation: `python -m earthgrep_eval registry ... --ann 100000 --ann-region --ann-nprobe N --ann-recall`, one search per state over the tiles touching it, K = 100,000 cells (enough for the deepest rank scored; NC needs about 68,000). Recall is against an exact scan of the same tiles. Index `IVF16384_HNSW32,PQ32`, re-rank 10.

| query | nprobe | state (tiles) | ANN time | exact scan of the state | recall of exact top 1,000 / 100,000 | strict P@100 | strict R@3n |
|---|---|---|---|---|---|---|---|
| USPVDB linear | 128 | TX (153) | 9.2 s | 3.7 s | 0.96 / 0.83 | 0.29 | 0.21 |
| | | NC (46) | 3.1 s | 1.0 s | 0.50 / 0.45 | 0.19 | 0.13 |
| | | CO (73) | 0.1 s | 1.9 s | 0.00 / 0.00 (12 cells returned) | 0.00 | 0.00 |
| USPVDB linear | 512 | TX | 2.7 s | 2.3 s | 1.00 / 0.97 | 0.29 | 0.21 |
| | | NC | 1.7 s | 0.7 s | 0.83 / 0.80 | 0.30 | 0.23 |
| | | CO | 0.4 s | 1.1 s | 0.44 / 0.31 | 0.05 | 0.06 |
| USPVDB linear | 2048 | TX | 7.7 s | 2.2 s | 1.00 / 1.00 | 0.29 | 0.21 |
| | | NC | 4.9 s | 0.7 s | 0.99 / 0.99 | 0.34 | 0.27 |
| | | CO | 3.2 s | 1.1 s | 0.88 / 0.93 | 0.08 | 0.09 |
| OSM linear, dated | 2048 | TX / NC / CO | 3.3 / 1.4 / 1.5 s | 2.2 / 0.7 / 1.0 s | ≥ 0.91 / ≥ 0.93 | 0.19 / 0.17 / 0.03 | 0.18 / 0.18 / 0.04 |
| *exact scan, same USPVDB probe (test 11 re-evaluation)* | | | | | | 0.22 / 0.31 / 0.06 | 0.22 / 0.14 / 0.08 |

At nprobe 128 and 512 the OSM probe behaves the same way: recall in TX 0.77–0.96, NC 0.28–0.82, CO 0–0.32 (236 cells returned at 128).

"Exact scan of the state" is the time to score every cell of those tiles and keep the top 100,000, with 8 threads. Its tiles had been read by earlier runs, so most came from the page cache (64 GB RAM). A cold read of TX (153 tiles, about 10 GB) would add a few seconds from the SSD.

**Reading**
- **The region filter fixes the starved states.** At nprobe 2048, Colorado's search finds 93% of the exact regional top 100,000, against no cells at all in a national top million (test 12). With the registry's linear probe, strict P@100 is TX 0.29, NC 0.34 and CO 0.08. That is as good as or better than the exact scan with the D11 objects, because objects grow only from returned cells and stay small (median 70–120 ha).
- **Filtered IVF needs a much larger nprobe, and how much depends on the region.** The lists nearest the query are chosen without regard to the region, and then most of their cells are filtered out. TX is fine at 512. CO needs 2048: its best cells lie in lists far from the query's nearest ones, and at 128 the search returns 12 cells.
- **For a state-sized region the exact scan is faster.** It takes 0.7–2.2 s (warm) against 1.4–7.7 s for the ANN at the nprobe that gives full recall, and it is exact by definition. A state is 50–150 tiles, which an 8-thread scan reads in about a second per 50 tiles.

**What this means for search (D3, still open)**
- **Region + concept** ("solar farms in Colorado"): scan the region exactly with the probe, or read its precomputed score layer. No ANN needed.
- **National + small K** ("the 1,000 most solar-like places in the US", "more like this anywhere"): the ANN. This is where it is 100–1000× faster than a 100 s national scan (tests 7, 12).
- **National + whole category:** a precomputed score layer per concept. A national top K through the ANN is barely faster than a scan and still starves states (test 12).
- **Caveats:**
  - Timings are on one laptop, mostly warm cache, one query at a time.
  - The region is "tiles touching the state", so it reads somewhat more than the state.
  - Larger regions (several states) shift the balance towards the ANN; not measured.

## Still to run (from `docs/CONTEXT.md` §11)

- ~~Probe trained on OSM solar polygons, tested in TX~~ (test 12: 43 states, tested in TX, NC, CO).
- Data centre vs warehouse vs container terminal separation.
- Clone and run `yagays/alphaearth-embeddings` on a small region.
- Oxnard greenhouses (test 1 with different coordinates) and a land-rich tile to list false-positive classes.
