"""Static sections of ATLAS_REPORT.md: methods, deviations from the plan, limitations (written by the supervisor)."""

METHODS = """## Methods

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
"""

DEVIATIONS = """## Deviations from the plan (decided by the supervisor, as instructed)

1. **EIA-860 annual -> EIA-860M (August 2026 generator file).** The annual zips returned HTTP 503 or an HTML page; the
   monthly 860M xlsx carries the same plant locations and operating years.
2. **OSM via osmium on the Geofabrik US extract** (2026-10-14), not Overpass: one local pass, no rate limits.
3. **P0.5 10 m target missed; no index fallback.** 256 queries over the whole 10 m subset took 547 s (target <= 6 min).
   Because every evaluation is on TEST anyway, 10 m search was restricted to the TEST tiles (2.78B valid cells) and kept
   exact instead of using the 0.4 % index fallback. The 40 m target (<= 30 s) was missed by under 1 s (30.7-30.9 s).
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
"""

LIMITATIONS = """## Limitations

- **Labels.** OSM is incomplete, so object precision is a lower bound (an unmapped true object counts as a miss); CDL and
  NLCD are 30 m classified rasters with their own errors; EIA / USWTDB are points (buffered).
- **Coverage.** 178 tiles of the US, 50 of them TEST; results may not hold elsewhere. One year (2024), except P7.
- **Evaluation.** Coarse site linking and "cell intersects object" favour large objects; list depth is capped by k; one
  run per method (bootstrap CIs only in the large-object experiment); many methods x concepts, no correction for
  multiple comparisons.
- **Simulations.** M10's oracle is the ground truth itself (clean or 10 % flipped), not a user; M9 learns the text
  mapping from only ~300 training concepts per fold.
- **Cost** figures are estimates from the spot price ($1.74/h [calc]), not from billing.
"""
