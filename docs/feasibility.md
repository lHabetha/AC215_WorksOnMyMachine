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

## Still to run (from `docs/CONTEXT.md` §11)

- Probe trained on OSM solar polygons in CA, tested in TX (precision@100) — the decisive test after the result of test 2.
- Data centre vs warehouse vs container terminal separation.
- Clone and run `yagays/alphaearth-embeddings` on a small region.
- Oxnard greenhouses (test 1 with different coordinates) and a land-rich tile to list false-positive classes.
