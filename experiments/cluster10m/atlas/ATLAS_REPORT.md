# Concept atlas

Prefix `gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/atlas/`. Updated 2026-10-18 11:33 UTC. The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind. Map data (c) OpenStreetMap contributors, ODbL. OSM-based precision is a lower bound (unmapped objects count as misses).

## 1. Executive summary

- **Concepts evaluated:** 370 of 370 (325 objects, 45 landcover).
- **Tiers** (best method and resolution; A >= 0.7, B 0.4-0.7, C < 0.4): A 53, B 23, C 294. Examples A: corn, shrub/scrub, soybeans, cultivated crops, winter wheat, evergreen forest; B: power=generator, generator:source=solar, natural=tree, amenity=parking, other hay/non alfalfa, natural=wetland; C: solar pv, landuse=landfill, wind turbine, gas, battery, power=pole.
- **Winning method** (most concepts where it is best): M5 68, M6 68, M1 52, M2 40, M2b_20 31.
- **10 m vs 40 m** (best method each): 10 m better by >= 0.05 in 69, worse by >= 0.05 in 18, within 0.05 in 283 of 370 concepts.
- **Where it works:** crops and landcover (most tier A); large or distinctive objects (power generators, solar, parking, wetlands) reach tier B; most OSM object classes, especially small ones (< 1,000 m2), stay in tier C.
- **Best queries:** a trained probe (M5 / M6) beats seeds and centroids (mean headline 0.15-0.17 vs 0.09-0.15); a single seed (M1) 'wins' 52 concepts only where every method scores < 0.1 (ties near zero). Averaging over large objects does not help (large-object experiment: all variants ~0.09-0.10).
- **Feedback:** 5 rounds of 20 labelled sites raise mean residual precision 0.13 -> 0.18 (40 m) and 0.15 -> 0.20 (10 m) with clean labels, ~0.16-0.18 with 10 % flipped labels.
- **Zero-shot text:** weak (mean 0.05-0.07 vs 0.15-0.16 for the oracle probe); feedback from a text start doubles it (0.06 -> 0.11-0.12) but stays below feedback from examples.
- **Cheaper search is almost free:** cluster index at 0.4 % of cells loses ~0.002-0.004 precision; East/West transfer costs ~0.007; MLP re-rank gains ~0.01-0.016.
- **Change detection:** a generic 2018 -> 2024 change score finds none of the 733 new EIA plants in its top sites; the targeted crop/grass -> solar score reaches p@50 0.06.

## Performance (P0.5)

After (fast engine, 256 queries):

| pass | wall s | GMAC/s | GB/s int8 | gemm thread-s | top-k thread-s |
|---|---|---|---|---|---|
| l40-cold | 27.900 | 390.900 | 1.390 | 314.629 | 734.359 |
| l40-warm | 27.100 | 417.200 | 1.430 | 317.895 | 668.975 |
| l10-cold | 573.400 | 293.000 | 1.080 | 4496.404 | 15196.450 |

Before (the study's bench40m.exact passes):

| level | queries | scan s | GMAC/s | GB/s |
|---|---|---|---|---|
| l40 | 119 | 173.400 | 26.600 | 0.280 |
| l20 | 119 | 589.100 | 31.300 | 0.320 |
| l10 | 119 | 3397.000 | 21.700 | 0.230 |

In production (P2 batches, exact search on the TEST tiles at 10 m and all subset tiles at 40 m; median per batch; engine v3 = process-parallel scan with pread blocks, from 2026-10-17 10:50 UTC):

| level | engine | batches | queries | search s | GMAC/s |
|---|---|---|---|---|---|
| 10 m | v2 threads | 2 | 228 | 219.400 | 215.300 |
| 10 m | v3 processes | 60 | 228 | 90.100 | 451.900 |
| 40 m | v2 threads | 16 | 911 | 47.200 | 248.500 |

## Method comparison (median over concepts)

| level | method | concepts | median | mean |
|---|---|---|---|---|
| 40 m | M1 | 370 | 0.016 | 0.092 |
| 40 m | M2 | 370 | 0.020 | 0.118 |
| 40 m | M2b_20 | 370 | 0.020 | 0.133 |
| 40 m | M2b_50 | 354 | 0.020 | 0.141 |
| 40 m | M3 | 370 | 0.020 | 0.130 |
| 40 m | M4_k4 | 370 | 0.018 | 0.115 |
| 40 m | M4_k8 | 369 | 0.000 | 0.109 |
| 40 m | M5 | 370 | 0.020 | 0.154 |
| 40 m | M6 | 370 | 0.020 | 0.163 |
| 10 m | M1 | 370 | 0.020 | 0.098 |
| 10 m | M2 | 370 | 0.020 | 0.129 |
| 10 m | M2b_20 | 370 | 0.020 | 0.140 |
| 10 m | M2b_50 | 354 | 0.020 | 0.147 |
| 10 m | M3 | 370 | 0.040 | 0.145 |
| 10 m | M4_k4 | 370 | 0.020 | 0.129 |
| 10 m | M4_k8 | 369 | 0.020 | 0.128 |
| 10 m | M5 | 370 | 0.040 | 0.163 |
| 10 m | M6 | 370 | 0.040 | 0.171 |

## Large-object experiment

| variant | concepts | mean precision@50 |
|---|---|---|
| a_10m_pixel | 36 | 0.103 |
| b_10m_16x16 | 36 | 0.101 |
| b_10m_2x2 | 36 | 0.102 |
| b_10m_4x4 | 36 | 0.103 |
| b_10m_8x8 | 36 | 0.103 |
| c_10m_object | 36 | 0.098 |
| d_160m_cell | 36 | 0.076 |
| d_20m_cell | 36 | 0.100 |
| d_40m_cell | 36 | 0.094 |
| d_80m_cell | 36 | 0.090 |
| e_40m_object | 36 | 0.088 |

## P3/P4: relevance feedback (residual precision per round, mean over concepts)

| start | level | oracle | concepts | round 0 | round 1 | round 2 | round 3 | round 4 | round 5 |
|---|---|---|---|---|---|---|---|---|---|
| m10 | 40 m | clean | 370 | 0.130 | 0.155 | 0.165 | 0.174 | 0.179 | 0.184 |
| m10 | 40 m | noisy | 370 | 0.130 | 0.150 | 0.156 | 0.164 | 0.163 | 0.164 |
| m10 | 10 m | clean | 370 | 0.145 | 0.173 | 0.193 | 0.202 | 0.204 | 0.202 |
| m10 | 10 m | noisy | 370 | 0.145 | 0.158 | 0.173 | 0.175 | 0.175 | 0.177 |
| m10_from_m9 | 40 m | clean | 370 | 0.055 | 0.078 | 0.090 | 0.099 | 0.103 | 0.109 |
| m10_from_m9 | 40 m | noisy | 370 | 0.055 | 0.067 | 0.073 | 0.080 | 0.085 | 0.083 |
| m10_from_m9 | 10 m | clean | 370 | 0.062 | 0.088 | 0.105 | 0.110 | 0.123 | 0.120 |
| m10_from_m9 | 10 m | noisy | 370 | 0.062 | 0.077 | 0.081 | 0.089 | 0.087 | 0.090 |

## P3: M8 cluster-label bridge (10 m, k = 65,536)

| method | concepts | median headline |
|---|---|---|
| M8_n1 | 369 | 0.020 |
| M8_n5 | 369 | 0.020 |
| M8_n20 | 369 | 0.020 |
| (M3 at 10 m) | 370 | 0.040 |
| (M5 at 10 m) | 370 | 0.040 |

## P4: zero-shot text bridge vs lookup vs oracle

M9_lin / M9_mlp: text embedding -> probe direction learned on the other concept folds; M9b: the M5 probe of the nearest training concept by text.

| level | method | concepts | median headline | mean headline |
|---|---|---|---|---|
| 40 m | M9_lin_bge | 370 | 0.000 | 0.055 |
| 40 m | M9_mlp_bge | 370 | 0.000 | 0.055 |
| 40 m | M9b_bge | 370 | 0.000 | 0.069 |
| 40 m | M9_lin_minilm | 370 | 0.003 | 0.064 |
| 40 m | M9_mlp_minilm | 370 | 0.000 | 0.056 |
| 40 m | M9b_minilm | 370 | 0.000 | 0.066 |
| 40 m | oracle M5 | 370 | 0.020 | 0.154 |
| 10 m | M9_lin_bge | 370 | 0.020 | 0.062 |
| 10 m | M9_mlp_bge | 370 | 0.000 | 0.060 |
| 10 m | M9b_bge | 370 | 0.004 | 0.072 |
| 10 m | M9_lin_minilm | 370 | 0.020 | 0.073 |
| 10 m | M9_mlp_minilm | 370 | 0.000 | 0.051 |
| 10 m | M9b_minilm | 370 | 0.001 | 0.071 |
| 10 m | oracle M5 | 370 | 0.040 | 0.163 |

## P5: resolution ladder (M3 / M5 / M6)

| level | method | concepts | median headline |
|---|---|---|---|
| 10 m | M3 | 370 | 0.040 |
| 10 m | M5 | 370 | 0.040 |
| 10 m | M6 | 370 | 0.040 |
| 20 m | M3 | 370 | 0.020 |
| 20 m | M5 | 370 | 0.020 |
| 20 m | M6 | 370 | 0.020 |
| 40 m | M3 | 370 | 0.020 |
| 40 m | M5 | 370 | 0.020 |
| 40 m | M6 | 370 | 0.020 |
| 80 m | M3 | 370 | 0.000 |
| 80 m | M5 | 370 | 0.007 |
| 80 m | M6 | 370 | 0.020 |
| 160 m | M3 | 370 | 0.000 |
| 160 m | M5 | 370 | 0.020 |
| 160 m | M6 | 370 | 0.020 |

## P5: transfer, re-rank, index check

| measure | concepts | median | mean |
|---|---|---|---|
| transfer drop M5 (in-domain - cross-domain), 40 m | 349 | 0.000 | 0.006 |
| M7 MLP re-rank gain over M6 top 5,000, 40 m | 370 | 0.000 | 0.011 |
| transfer drop M5 (in-domain - cross-domain), 10 m | 349 | 0.000 | 0.007 |
| M7 MLP re-rank gain over M6 top 5,000, 10 m | 370 | 0.000 | 0.016 |
| index loss (exact - index) k131072 share 0.001 | 370 | 0.000 | 0.008 |
| index loss (exact - index) k131072 share 0.004 | 370 | 0.000 | 0.002 |
| index loss (exact - index) k65536 share 0.001 | 370 | 0.000 | 0.011 |
| index loss (exact - index) k65536 share 0.004 | 370 | 0.000 | 0.003 |
| index loss (exact - index) l40k16384 share 0.001 | 370 | 0.000 | 0.010 |
| index loss (exact - index) l40k16384 share 0.004 | 370 | 0.000 | 0.004 |

## P5: composition (40 m)

| pair | method | p@50 | p@200 |
|---|---|---|---|
| power=generator x shrub/scrub | vector_sum | 0.120 | 0.085 |
| power=generator x shrub/scrub | search_A_filter_B | 0.520 | 0.390 |
| power=generator x shrub/scrub | A_only | 0.300 | 0.160 |
| generator:source=solar x shrub/scrub | vector_sum | 0.040 | 0.045 |
| generator:source=solar x shrub/scrub | search_A_filter_B | 0.500 | 0.330 |
| generator:source=solar x shrub/scrub | A_only | 0.320 | 0.180 |
| amenity=parking_space x developed, high intensity | vector_sum | 0.020 | 0.010 |
| amenity=parking_space x developed, high intensity | search_A_filter_B | 0.020 | 0.010 |
| amenity=parking_space x developed, high intensity | A_only | 0.020 | 0.010 |
| amenity=parking x developed, medium intensity | vector_sum | 0.300 | 0.260 |
| amenity=parking x developed, medium intensity | search_A_filter_B | 0.260 | 0.190 |
| amenity=parking x developed, medium intensity | A_only | 0.260 | 0.190 |
| landuse=grass x developed, open space | vector_sum | 0.300 | 0.245 |
| landuse=grass x developed, open space | search_A_filter_B | 0.040 | 0.080 |
| landuse=grass x developed, open space | A_only | 0.040 | 0.080 |
| leisure=swimming_pool x developed, medium intensity | vector_sum | 0.000 | 0.020 |
| leisure=swimming_pool x developed, medium intensity | search_A_filter_B | 0.000 | 0.000 |
| leisure=swimming_pool x developed, medium intensity | A_only | 0.000 | 0.000 |
| landuse=farmland x cultivated crops | vector_sum | 0.200 | 0.170 |
| landuse=farmland x cultivated crops | search_A_filter_B | 0.240 | 0.195 |
| landuse=farmland x cultivated crops | A_only | 0.240 | 0.195 |
| landuse=residential x developed, medium intensity | vector_sum | 0.260 | 0.395 |
| landuse=residential x developed, medium intensity | search_A_filter_B | 0.140 | 0.170 |
| landuse=residential x developed, medium intensity | A_only | 0.140 | 0.170 |
| natural=wetland x woody wetlands | vector_sum | 0.560 | 0.495 |
| natural=wetland x woody wetlands | search_A_filter_B | 0.560 | 0.495 |
| natural=wetland x woody wetlands | A_only | 0.560 | 0.495 |
| natural=water x open water | vector_sum | 0.040 | 0.100 |
| natural=water x open water | search_A_filter_B | 0.220 | 0.255 |
| natural=water x open water | A_only | 0.220 | 0.255 |

## P6: gallery

`gs://earthgrep-dev-layers/cluster10m-20261016T083159Z/atlas/gallery/index.html` (NAIP chips of the top TEST sites, hits green, misses red).

## P7: change detection 2018 -> 2024 (10 m, all subset tiles)

New EIA plants (operating year 2019-2024): {'eia:solar_pv': 690, 'eia:wind': 43}.

| score | p@50 | p@200 | recall@200 | recall@1000 |
|---|---|---|---|---|
| change | 0.000 | 0.000 | 0.000 | 0.000 |
| target | 0.060 | 0.025 | 0.007 | 0.014 |

## Size floor (M5 probe, objects by median polygon area)

A size class is 'searchable' when its median precision@50 reaches 0.4 (tier B).

| level | median area | concepts | median p@50 | concepts >= 0.4 |
|---|---|---|---|---|
| 40 m | 0-100 m2 | 71 | 0.000 | 3 |
| 40 m | 100-1000 m2 | 108 | 0.020 | 4 |
| 40 m | 1000-10000 m2 | 78 | 0.020 | 4 |
| 40 m | 10000-100000 m2 | 35 | 0.060 | 4 |
| 40 m | 100000-1e+09 m2 | 5 | 0.360 | 2 |
| 10 m | 0-100 m2 | 71 | 0.020 | 2 |
| 10 m | 100-1000 m2 | 108 | 0.020 | 4 |
| 10 m | 1000-10000 m2 | 78 | 0.040 | 6 |
| 10 m | 10000-100000 m2 | 35 | 0.080 | 5 |
| 10 m | 100000-1e+09 m2 | 5 | 0.360 | 2 |

## Methods

- **Data.** AlphaEarth Foundations Satellite Embedding V1, 2024, 64-d int8 (de-quantised (v/127.5)^2 * sign(v), -128 =
  masked), on the 178-tile subset at 10 / 20 / 40 / 80 / 160 m. Splits (c10.atlassplits, seed 20261017): 30 spatial
  blocks (k-means on tile centres), assigned 60 / 20 / 20 by tile count inside each of 5 longitude bands -> 90 TRAIN /
  38 VAL / 50 TEST tiles; transfer split east (98) / west (80) of -100 deg.
  Concept folds: 5, for the text bridge.
- **Concepts** (370 evaluated): OSM tag=value pairs enumerated automatically from the Geofabrik US extract (>= 30 TRAIN and
  >= 15 TEST objects), CDL 2024 crops, NLCD 2024 classes, USWTDB wind turbines, EIA-860M plants. POINT RULE: training
  positives come from polygons only (points only for point-dominated concepts); points are evaluation-only.
- **Search.** Every query is searched exactly (int8 dot products over all valid cells, top k = 320,000 / 80,000 / 20,000 /
  5,000 / 1,250 at 10 / 20 / 40 / 80 / 160 m) on the TEST tiles; c10.fastexact (fused GEMM + incremental top-k).
- **Metrics.** OBJECT concepts: cells -> sites (single linkage on a coarse grid); a site is a hit if one of its cells
  intersects a TEST object (points buffered); precision@50 / @200 over sites, AP@1000; recall where < 1,000 TEST
  objects. LANDCOVER concepts: cell precision@1,000 / @10,000 against the raster, sample AP. "Headline" = precision@50
  (objects) or cell precision@1,000 (landcover). Tiers: A >= 0.7, B 0.4-0.7, C < 0.4 (best method and resolution).
- **Methods.** M1 single seed cell; M2 mean of 5 seeds; M2b mean of 20 / 50 seeds; M3 centroid of all TRAIN positives;
  M4 k-means prototypes (k = 4 / 8, max); M5 class-balanced L2 logistic probe (TRAIN positives vs 200,000 TRAIN background
  cells, C by VAL AP); M6 M5 + 2 rounds of hard negatives; M7 MLP re-rank of M6's top 5,000; M8 cluster-label bridge
  (k = 65,536 index); M9 text -> probe direction (ridge / MLP, bge-small and MiniLM, 5-fold over concepts), M9b nearest
  known concept's probe; M10 simulated relevance feedback (20 sites per round, 5 rounds, clean and 10 % flipped labels).

## Deviations from the plan (decided by the supervisor, as instructed)

1. **EIA-860 annual -> EIA-860M (August 2026 generator file).** The annual zips returned HTTP 503 or an HTML page; the
   monthly 860M xlsx carries the same plant locations and operating years.
2. **OSM via osmium on the Geofabrik US extract** (2026-10-14), not Overpass: one local pass, no rate limits.
3. **P0.5 10 m target missed; no index fallback.** 256 queries over the whole 10 m subset took 547 s (target <= 6 min).
   Because every evaluation is on TEST anyway, 10 m search was restricted to the TEST tiles (2.78B valid cells) and kept
   exact instead of using the 0.4 % index fallback. The 40 m target (<= 30 s) was missed by under 1 s in the first
   run (30.7-30.9 s) and met in the re-run after the preemption (27.1-27.9 s; 10 m 573 s); the table shows the re-run.
4. **Engine changes during P2.** v2: shared per-query top-k threshold; v3: process-parallel scan (24 processes, shared
   threshold in shared memory, pread blocks) after the GIL was found to be the limit; queries searched in passes of
   <= 256 after an out-of-memory kill (720 queries x k = 320,000 in one pass). Exactness re-verified against brute force
   after each change. 10 m P2 batch: 219 s -> 90 s search.
5. **M6 hard negatives** come from the TRAIN background sample, not from an exhaustive TRAIN search. Background
   samples: 10M TRAIN cells at 10 m, 5M at 20 / 40 m, 3M at 80 m and 1M at 160 m (below the planned 5M at the coarse
   levels, which have far fewer cells), 1M each in VAL and TEST.
6. **M10 precision is residual** (only sites / cells not yet labelled count), and the update is Rocchio while there are
   < 3 positive sites, a refitted probe afterwards.
7. **Splits** come out at 90 / 38 / 50 tiles (51 / 21 / 28 %), not exactly 60 / 20 / 20: whole spatial blocks are
   assigned, and blocks differ in size.
8. **Units longer than ~30 min.** The text-bridge searches (p4_m9_l40 45 min, p4_m9_l10 90 min) ran as single units;
   their serial per-file uploads were the slow part. Large-object batches took 19-27 min.
9. **lo_b02** failed twice (empty candidate list after the shared-threshold change) and was OOM-killed once; it was
   re-run after the fixes (versions @2, @3). The first bench run was stopped for the engine fix; EIA downloads failed
   in P1 (item 1). No other unit failed in P2-P7.
10. **Spot preemption** on 2026-10-18 10:02 UTC (P6 running): the Cloud Scheduler job restarted the VM at 10:05 and the
   atlas resumed; the wiped local SSD was rebuilt (layers, resident arrays, labels; the benchmark re-ran), finished
   results were restored from the bucket (P7 change.json via fetch; reports and gallery restore results/ and logs/).
11. **Gallery (P6)**: the Planetary Computer STAC API rate-limited per-site searches (16 parallel, then serial); the final
   version runs one search per 1 deg cell (74 requests, 3 s apart) and matches sites to NAIP footprints locally:
   1,522 of 1,524 chips for 60 concepts.

## Limitations

- **Labels.** OSM is incomplete, so object precision is a lower bound (an unmapped true object counts as a miss); CDL and
  NLCD are 30 m classified rasters with their own errors; EIA / USWTDB are points (buffered).
- **Coverage.** 178 tiles of the US, 50 of them TEST; results may not hold elsewhere. One year (2024), except P7.
- **Evaluation.** Coarse site linking and "cell intersects object" favour large objects; list depth is capped by k; one
  run per method (bootstrap CIs only in the large-object experiment); many methods x concepts, no correction for
  multiple comparisons.
- **Simulations.** M10's oracle is the ground truth itself (clean or 10 % flipped), not a user; M9 learns the text
  mapping from only ~300 training concepts per fold.
- **Cost** figures are estimates from the spot price ($1.74/h [calc]), not from billing.

## Label sources

- osm: OpenStreetMap, Geofabrik US extract 2026-10-14
- nlcd: https://www.mrlc.gov/downloads/sciweb1/shared/mrlc/data-bundles/Annual_NLCD_LndCov_2024_CU_C1V1.zip
- cdl: https://www.nass.usda.gov/Research_and_Science/Cropland/Release/datasets/2024_30m_cdls.zip
- uswtdb: https://energy.usgs.gov/uswtdb/assets/data/uswtdbCSV.zip
- eia: https://www.eia.gov/electricity/data/eia860m/xls/august_generator2026.xlsx

Dropped concepts / sources: 2034 (see labels/concepts.json).

## Plots

![methods.png](methods.png)
![size.png](size.png)
![large_objects.png](large_objects.png)

## VM hours and cost

~50.9 h in the cluster10m runs so far (~$89 at $1.74/h spot [calc]).
