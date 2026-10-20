# MS2 model: k-means over the 40 m CONUS embeddings (baseline)

Our search does not train a foundation model. The embeddings are Google's AlphaEarth vectors (64-d, int8). The one
model we fit is **spherical k-means**, which partitions all 5.35 billion 40 m US cells into 65,536 clusters. Search
uses it like a library catalogue: score the 65,536 centroids against the query, then read only the few hundred
clusters whose centroids score best. Index layout and build: [index-build.md](index-build.md).

## Dataset

| | |
|---|---|
| Source | AlphaEarth Foundations Satellite Embedding V1, annual 2024, `gs://alphaearth_foundations/satellite_embedding/v1/annual/2024/` (read anonymously over HTTPS) |
| Level | 40 m (COG overview 2 = mean of 4×4 native 10 m vectors, re-normalised by Google) |
| Area | 1,537 tiles touching the 48 contiguous states + DC (Census cartographic boundaries 2024, 1:5M) |
| Cells | 5,355,636,448 valid; 1,935,287 dropped as UTM-zone duplicates; **5,353,701,161 kept** (4,879,514,916 inside a state) |

## Sample design

- Pass 1 keeps every valid, deduplicated cell with probability 0.005 (Bernoulli, seeded per tile with
  `crc32(tile_id)` and the build seed). That gives a pool of 26,769,710 cells, uniform over all kept cells (US-NONE
  cells included, so coast and border clusters are represented).
- From the pool, **20,000,000 cells** are drawn without replacement (seed 0). This matches Experiment 1's sample
  size: about 305 training points per centroid at k = 65,536.
- Vectors are de-quantised (`(v/127.5)^2 · sign(v)`) and normalised to unit length.

## Hyperparameters

| | Value | Why |
|---|---|---|
| k | **65,536** | Linus's change before launch. Finer clusters are purer for later cluster labelling, coarser groups can be derived from the centroids, and ids 0–65,535 still fit uint16. Experiment 3 trained k = 65,536 at 10 m. |
| Objective | mean cosine of each point to its centroid (spherical k-means), summed in **float64** | FAISS's float32 sum froze at 2^24 and stopped training early (Experiment 3) |
| Init | 65,536 distinct sample points, seed 0 | FAISS's default rule |
| Assignment in training | HNSW graph over the centroids (M 32, efSearch 32), rebuilt every iteration | exact search is ~4× the work of k = 16,384; same choice as Experiment 3 |
| Update | normalised sum of member points (float64) | |
| Empty clusters | split the largest cluster (FAISS's rule) | |
| Stop | relative objective change < 1e-4 in 2 consecutive iterations, max 25 | |
| Final objective | measured **exactly** (brute force) on the 20 M sample | |

**Centroid version:** `km-aef-v1-2024-l40-k65536-20261019T2342Z-s0-71f2376d3107`. Saved as `centroids.f32`
(float32 [65,536 × 64], little-endian). The full sha256 is in the manifest.

## Objective curve

| Iteration | Mean cosine (HNSW-assigned) | Relative change | Empty clusters re-seeded | Largest cluster share | Seconds |
|---|---|---|---|---|---|
| 1 | 0.953566 | – | 0 | 0.0119 % | 8.2 |
| 2 | 0.964381 | 1.1e-2 | 1 | 0.0092 % | 7.7 |
| 3 | 0.965689 | 1.4e-3 | 3 | 0.0083 % | 7.1 |
| 4 | 0.966170 | 5.0e-4 | 0 | 0.0068 % | 6.8 |
| 5 | 0.966537 | 3.8e-4 | 3 | 0.0062 % | 7.4 |
| 6 | 0.966685 | 1.5e-4 | 0 | 0.0050 % | 6.5 |
| 7 | 0.966867 | 1.9e-4 | 3 | 0.0050 % | 6.8 |
| 8 | 0.966964 | 1.0e-4 | 1 | 0.0049 % | 6.5 |
| 9 | 0.967054 | 9.4e-5 | 1 | 0.0048 % | 6.8 |
| 10 | 0.967137 | 8.6e-5 | 1 | 0.0050 % | 6.5 |
| final (exact) | **0.967230** | | 1 empty | 0.0048 % | |

Training stopped by the tolerance rule after 10 iterations, in about 70 s. Most of the step's 589 s went to the final
exact objective (brute force at k = 65,536 runs at ~37 k cells/s). The curve is still rising slowly (+0.0001 per
iteration), so more iterations would improve the objective a little. Recall (below) is what decides whether they
are worth it.

**Assigning all 5.35 B cells:** HNSW (M 32) over the final centroids. efSearch is chosen as the smallest value in
{16, 24, 32, 48, 64, 96} whose top-1 agreement with brute force on 1 M sample cells reaches 0.999 (Experiment 3's
rule):

| efSearch | top-1 agreement with brute force | cells/s (check) |
|---|---|---|
| 16 | 0.99864 | 7.5–8.0 M |
| **24 (chosen)** | **0.99949** | 5.5–6.1 M |

## Experiment log: verification of build `aef-v1-2024-l40-k65536-20261019T2342Z`

Evaluation: recall@50 of cluster search against exact search over the same cells. Queries are the vectors of 20
random real cells per state (5 for CONUS), seeded. Full table, method and latency: [index-build.md](index-build.md#verification-docsms2logsverify-aef-v1-2024-l40-k65536-20261019t2342zjson).

| Run | Region | k | recall@50 at 0.1 % / 0.2 % / 0.4 % | Pass (≥ 0.95 at 0.4 %) |
|---|---|---|---|---|
| RI sample (`make sample`, Mac) | US-RI | 256 | – / 0.560 / 0.634 | no (k = 256 is a smoke test: 0.4 % ≈ 1 cluster) |
| RI sample, k = 4,096 (Mac) | US-RI | 4,096 | 0.630 / 0.765 / 0.900 | no |
| **CONUS build** | US-MA | 65,536 | 0.662 / 0.736 / **0.854** | **no** |
| **CONUS build** | US-CO | 65,536 | 0.934 / 0.984 / **1.000** | yes |
| **CONUS build** | US-TX | 65,536 | 0.968 / 0.995 / **1.000** | yes |
| **CONUS build** | CONUS | 65,536 | 1.000 / 1.000 / **1.000** | yes |
| follow-up | US-MA, NJ, CT, RI at 1 / 2 / 5 % | 65,536 | MA 0.960 / 0.996 / 1.000, NJ 0.984 / 0.999 / 1.000, CT 0.823 / 0.920 / 0.991, RI 0.848 / 0.941 / 0.985 | – |
| min-cells rule, floor 200,000 | MA / NJ / CT / RI | 65,536 | 0.981 / 0.996 / **0.939** / 0.999 | MA, NJ, RI yes; CT no |
| min-cells rule, floor 655,360 | MA / NJ / CT / RI | 65,536 | 1.000 / 1.000 / 0.998 / 1.000 | **yes, all** (~55 ms) |

Reading: with one set of 65,536 global centroids, a fixed *fraction* is too small a scan for small states. Recall
tracks the absolute number of cells scanned (about 400 k cells or more gave ≥ 0.99 in every state tested). The serving
rule needs a floor: max(0.4 %, 655,360 cells) passes every state tested (index-build.md). The structural checks (offsets, sha256, 10/10 vectors equal to
the source COG, 10,000/10,000 state labels inside their polygon) all pass.

## Next iterations

1. **Concept average vectors** (small separate job): for each concept in the atlas list, average the embeddings of its
   seed cells into one query vector, and store those as `concepts.f32` next to the centroids. This is cheap, needs no
   index rebuild, and gives the web app ready-made queries.
2. **Probes later:** logistic-regression probes per concept (Experiments 4–5: about 1.7× the precision of a single
   seed). The probe's 64 weights are just another query vector for the same index.
3. **Model knobs to test:** more k-means iterations (the objective is still rising slowly); k = 16,384 vs 65,536 at
   equal scan fraction; HNSW efSearch 24 vs 32 for assignment.
