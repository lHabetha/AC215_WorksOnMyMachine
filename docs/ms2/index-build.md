# MS2: the CONUS 2024 40 m cluster index

**Build `aef-v1-2024-l40-k65536-20261019T2342Z`** →
`gs://earthgrep-dev-layers/index/l40-2024/aef-v1-2024-l40-k65536-20261019T2342Z/`

One file pair per US state (48 contiguous + DC, plus `US-NONE` for cells outside every state). Inside each file the
cells are grouped by k-means cluster (65,536 clusters), so a query reads only the few clusters whose centroids match
it. This is the layout of Experiment 1, which matched exact search while scanning 0.4 % of the cells.

## What each step does, and why

```
AEF COGs (1,537 tiles, 40 m overview)
   │ pass 1a  extract   per tile: drop masked + out-of-zone cells, label state, sample      ~5 min
   ▼
tmp-build/…/tiles/<tile>/{vec,ids,reg,sample}.npy  (local NVMe + bucket)
   │ k-means           20 M sampled cells → 65,536 centroids                                 ~10 min
   │ pass 1b  assign   nearest centroid of every cell (HNSW, efSearch 24) → clu.npy          ~20 min
   ▼
   │ pass 2   shard    per state: gather its rows, sort by cluster, write .bin + .offsets
   ▼
index/l40-2024/<build_id>/{US-XX.bin, US-XX.offsets, centroids.f32, manifest.json}
```

- **40 m, not 10 m:** 16× fewer cells than 10 m. In the concept atlas (Experiment 5) precision@50 at 40 m was 0.163,
  against 0.171 at 10 m. The whole country fits in one machine's RAM (≈ 390 GB), and the build costs a few dollars.
- **State shards:** most queries are about a place ("solar farms in Texas"). A state file is the natural unit to
  load, cache and serve, and the largest one (Texas, 430 M cells, 31 GB) still fits in memory. A whole-US query is the
  same search over every state file.
- **k-means clusters (k = 65,536):** each cell is stored next to similar cells. A query scores the 65,536 centroids
  (64 numbers each) and then reads only the best clusters, about 0.1–0.4 % of the cells. Clusters are trained once
  for the whole of CONUS and shared by all states, so a centroid id means the same thing everywhere. Why 65,536 rather
  than Experiment 1's 16,384: finer clusters are purer for later cluster labelling, coarser groups can be derived from
  the centroids, and ids still fit in uint16. See [model.md](model.md).
- **Two-pass sort:** sorting all 5.35 B cells by cluster at once would need about 450 GB of the VM's 496 GB.
  - Pass 1 works per tile, which is small and resumable: each finished tile leaves a done-marker in the bucket.
  - Pass 2 works per state, gathering only that state's rows from the tile chunks (each chunk is already sorted by
    state), and runs four states at a time under a memory budget.
  - A spot preemption (we had two) loses only the step in flight. The chunks come back from the bucket.
- **UTM dedupe (D14):** the AEF tiles of neighbouring UTM zones overlap by about 100 m, so the same ground appears
  twice. We keep a cell only in the tile whose zone's 6° longitude band contains the cell centre. This dropped
  **1,935,287 cells (0.036 %) in 413 tiles**, matching D14's earlier measurement (1,946,447, on the 1,532-tile set).
- **States by rasterizing:** the Census 1:5M state polygons are rasterized onto each tile's 40 m grid (cell centre
  rule). There is no per-cell point-in-polygon. The polygons are clipped to the shoreline, so coastal water and the
  Great Lakes fall into `US-NONE`.

## Tile selection: 1,537 vs 1,532 vs 1,924

- **1,537:** tiles touching the 49 Census state polygons. This build.
- **1,532:** tiles touching Natural Earth 1:110m US land (`conus-land`, D15).
- **1,924:** tiles touching the CONUS bounding box (`--region conus`, the ingest default; D15 lists test 7 and the
  l80 ANN index as its users). The 392 extra tiles are Mexico, Canada, the Gulf and open water (D15).

1,522 tiles are in both the 1,537 and 1,532 sets. Natural Earth's coarse coastline misses 15 tiles of real state
land (islands, capes) and adds 10 tiles of water. The bounding-box set fully contains ours. So the 1,532 vs 1,924 gap
is entirely tiles outside the US, and a state index needs none of them.

## Results

| | |
|---|---|
| Tiles | 1,537 |
| Valid cells read | 5,355,636,448 |
| Dropped as zone duplicates | 1,935,287 (0.036 %) |
| **Cells in the index** | **5,353,701,161** (4,879,514,916 in states, 474,186,245 `US-NONE`) |
| k-means | 20 M sample, k = 65,536, 10 iterations, objective 0.9672 |

The expected count was ~5.4 B: D13 measured 5,373,953,730 valid cells on the 1,532-tile set. Ours is 18 M (0.3 %)
lower because the selection swaps 10 water-only tiles for 15 coastal and land tiles, and because of the 1.9 M
dedupe.


## Verification

Files: `docs/ms2/logs/verify-aef-v1-2024-l40-k65536-20261019T2342Z.json` (the build's verify step) and
`docs/ms2/logs/recall-rules-aef-v1-2024-l40-k65536-20261019T2342Z.json` (scan-rule follow-up, same queries).

**Status. With the planned rule "scan 0.4 % of the region", the target recall@50 ≥ 0.95 is met for CO, TX and
whole-CONUS, but FAILS for Massachusetts (0.854).** With a "minimum candidate cells" rule (keep adding clusters until
at least N cells), Massachusetts passes: N = 200,000 gives 0.981, N = 655,360 gives 1.000. The index files are
correct; only the scan rule needs a floor. No rebuild is needed.

### Structure and data checks (all pass)

- **Offsets:** every region's offsets tile its .bin exactly (contiguous, start at 0, end at the file size), for all
  65,536 clusters. The cell counts equal the manifest.
- **sha256:** all 101 files (50 × .bin/.offsets + centroids) hash to the manifest values.
- **Vectors vs source:** 10 random cells re-read straight from their COG overview through an independent path
  (rasterio `OVERVIEW_LEVEL`, 1×1 window at the centre of the unpacked cell id): **10/10 byte-identical**.
- **State labels vs polygons:** 200 random cells per region (10,000 in total), point-in-polygon on the Census shapes:
  **0 outside their polygon**.
- **Unique ids:** pass 2 checks that no cell id appears twice in a region. Ids of different regions cannot collide,
  since each cell gets exactly one label.

### Recall@50 and latency

Method: 20 queries per state, 5 for whole CONUS. Each query is the de-quantised, normalised vector of a random real
cell (seeded). recall@50 = overlap of the cluster-search top 50 with the exact top 50 (exact = score every cell of
the region). Cluster search ranks the 65,536 centroids by inner product and reads clusters in that order until the
rule's cell budget is met. Latency is on the batch VM (c4d-highmem-64-lssd), one thread, region file in the page
cache. "Exact s/query" is a batched parallel scan (64 threads) divided by the number of queries. ✅ = mean recall ≥
0.95 (the target); ❌ = below.

| Region (cells) | Rule | Cells scanned (median) | recall@50 mean (min) | Latency ms median | Target |
|---|---|---|---|---|---|
| **US-MA** (13,328,900) | 0.1 % | 27 k | 0.662 (0.22) | 2.6 | ❌ |
| | 0.2 % | 37 k | 0.736 (0.22) | 2.9 | ❌ |
| | **0.4 %** | 63 k | **0.854** (0.22) | 4.7 | ❌ |
| | **min 200,000 cells** | 204 k | **0.981** (0.78) | 17.3 | ✅ |
| | **min 655,360 cells** | 664 k | **1.000** (1.00) | 55.4 | ✅ |
| | exact (scan all, 1 thread) | 13.3 M | **1.000** (1.00) | 969 | ✅ (by definition; checks the scan code) |
| | exact (64 threads, batched) | 13.3 M | 1.000 | 40–100 per query | ✅ |
| **US-CO** (168,471,641) | 0.1 % | 197 k | 0.934 (0.40) | 18.6 | ❌ |
| | 0.2 % | 366 k | 0.984 (0.72) | 31.2 | ✅ |
| | **0.4 %** | 699 k | **1.000** (1.00) | 58.8 | ✅ |
| | exact (64 threads, batched) | 168 M | 1.000 | 677 per query | ✅ |
| **US-TX** (429,991,798) | 0.1 % | 471 k | 0.968 (0.68) | 38.6 | ✅ |
| | 0.2 % | 891 k | 0.995 (0.90) | 72.2 | ✅ |
| | **0.4 %** | 1.75 M | **1.000** (1.00) | 135.0 | ✅ |
| | exact (64 threads, batched) | 430 M | 1.000 | 1,538 per query | ✅ |
| **CONUS**, 49 states, 5 queries (4,879,514,916) | 0.1 % | 4.9 M | 1.000 (1.00) | 366 | ✅ |
| | 0.2 % | 9.8 M | 1.000 (1.00) | 725 | ✅ |
| | **0.4 %** | 19.6 M | **1.000** (1.00) | 1,437 | ✅ |
| | exact (64 threads, batched) | 4.88 B | 1.000 | 47,493 per query | ✅ |

For CO, TX and CONUS, 0.2 % and 0.4 % already scan more than 200,000 cells, so a 200,000-cell floor does not change
those rows. A 655,360 floor only adds cells to CO's 0.1–0.2 % rows, which can only raise recall.

**Other small states, same rules** (recall-rules run; mean recall@50 (min), median latency):

| Region (cells) | 0.2 % | 0.4 % | min 200,000 | min 655,360 | exact, 1 thread |
|---|---|---|---|---|---|
| US-NJ (12,582,349) | 0.803 (0.32) ❌ | 0.876 (0.46) ❌ | 0.996 (0.98) ✅ 18 ms | 1.000 (1.00) ✅ 57 ms | 1.000, 934 ms |
| US-CT (8,082,477) | 0.654 (0.30) ❌ | 0.720 (0.30) ❌ | 0.939 (0.56) ❌ 18 ms | 0.998 (0.98) ✅ 56 ms | 0.999 \*, 602 ms |
| US-RI (1,785,994) | 0.638 (0.30) ❌ | 0.725 (0.36) ❌ | 0.999 (0.98) ✅ 18 ms | 1.000 (1.00) ✅ 53 ms | 1.000, 148 ms |

\* Full scan below 1.0: tied int8 scores at the 50th place are ordered differently by the one-thread scan and the
batched exact scan.

**Why small states fail on a fraction.** Recall depends on how many cells are scanned, not on the fraction: the
65,536 clusters are global, so 0.4 % of Massachusetts is only 63 k cells (about 20 clusters). Among the small states,
200,000 cells is enough for MA, NJ and RI but not for CT (0.939). 655,360 cells passes all four at about 55 ms.

**Recommendation for serving:** scan max(0.4 % of the region, 655,360 cells), where 655,360 = 10 × k for
k = 65,536 clusters. If "10 × k" in the rule meant k = 50 results (floor 200,000), CT stays below target. Lower floors can be tested
with `python -m earthgrep_index.clusters recall --min-cells N`.

## Timings and cost

| Step | Seconds | Notes |
|---|---|---|
| select | 9 | tile index + Census polygons |
| extract (pass 1a) | 298 | 1,537 tiles, 48 processes, ~18 M cells/s incl. upload to the bucket |
| k-means | 589 | ~70 s for 10 iterations, ~520 s for the final exact objective |
| assign (pass 1b) | 573 + 852 | preempted at 750/1,537 tiles. The resumed run did 776 tiles (2.6 B cells) at 3.3 M cells/s |
| shard (pass 2) | 2,700 | 50 regions, 4 at a time. Half in-RAM sort + duplicate check (~1 µs/cell, one thread), half single-stream upload (~88 MB/s) |
| verify | ~390 | |

VM time and dollars: [costs.md](costs.md). Next build: upload with parallel composite uploads and sort with a
parallel counting sort. Pass 2 then drops from 45 to ~10 min.

## Per-region sizes

Total: **5,353,701,161 cells, 385.5 GB** (vectors 64 B + id 8 B per cell, plus 1 MB of offsets per region).

| Region | Cells | .bin GB | Non-empty clusters |
|---|---|---|---|
| US-NONE | 474,186,245 | 34.14 | 30,969 |
| US-TX | 429,991,798 | 30.96 | 18,890 |
| US-CA | 256,079,929 | 18.44 | 19,752 |
| US-MT | 237,918,963 | 17.13 | 11,458 |
| US-NM | 196,794,383 | 14.17 | 12,214 |
| US-AZ | 184,493,010 | 13.28 | 11,018 |
| US-NV | 178,919,613 | 12.88 | 12,450 |
| US-CO | 168,471,641 | 12.13 | 12,924 |
| US-WY | 158,277,892 | 11.40 | 11,208 |
| US-OR | 157,012,657 | 11.30 | 13,792 |
| US-UT | 137,375,843 | 9.89 | 13,014 |
| US-MN | 136,569,334 | 9.83 | 11,244 |
| US-ID | 135,227,518 | 9.74 | 11,940 |
| US-KS | 133,165,104 | 9.59 | 13,173 |
| US-NE | 125,177,160 | 9.01 | 10,949 |
| US-SD | 124,790,318 | 8.98 | 12,452 |
| US-ND | 114,397,957 | 8.24 | 7,322 |
| US-OK | 113,130,176 | 8.15 | 14,509 |
| US-MO | 112,799,018 | 8.12 | 13,759 |
| US-WA | 109,777,454 | 7.90 | 10,239 |
| US-GA | 95,387,876 | 6.87 | 11,925 |
| US-FL | 94,613,753 | 6.81 | 5,892 |
| US-MI | 94,447,284 | 6.80 | 11,283 |
| US-IL | 91,193,042 | 6.57 | 13,965 |
| US-IA | 91,055,311 | 6.56 | 9,588 |
| US-WI | 90,851,830 | 6.54 | 11,707 |
| US-AR | 86,068,970 | 6.20 | 12,401 |
| US-AL | 83,674,217 | 6.02 | 11,919 |
| US-NC | 80,764,790 | 5.82 | 12,476 |
| US-NY | 79,423,857 | 5.72 | 10,746 |
| US-MS | 77,260,247 | 5.56 | 11,035 |
| US-LA | 76,808,630 | 5.53 | 8,309 |
| US-PA | 73,317,305 | 5.28 | 11,808 |
| US-TN | 68,183,613 | 4.91 | 11,267 |
| US-OH | 66,880,740 | 4.82 | 12,542 |
| US-VA | 65,615,208 | 4.72 | 12,007 |
| US-KY | 65,404,306 | 4.71 | 10,438 |
| US-IN | 58,540,352 | 4.21 | 12,839 |
| US-ME | 53,541,121 | 3.85 | 5,468 |
| US-SC | 50,324,212 | 3.62 | 10,746 |
| US-WV | 39,198,271 | 2.82 | 8,441 |
| US-MD | 16,830,080 | 1.21 | 10,096 |
| US-VT | 15,563,597 | 1.12 | 4,860 |
| US-NH | 15,028,701 | 1.08 | 4,138 |
| US-MA | 13,328,900 | 0.96 | 5,269 |
| US-NJ | 12,582,349 | 0.91 | 9,236 |
| US-CT | 8,082,477 | 0.58 | 4,832 |
| US-DE | 3,277,512 | 0.24 | 5,120 |
| US-RI | 1,785,994 | 0.13 | 1,505 |
| US-DC | 110,603 | 0.01 | 1,046 |

## File format

`{REGION}.bin`: for each cluster c = 0 … 65,535 in order, one block of
`int8 vectors [n_c × 64]` followed by `uint64 cell ids [n_c]` (little-endian).
`{REGION}.offsets`: `uint64 [65,536 × 2]` = (byte offset of cluster c's block, n_c). Vectors keep the source
quantisation (de-quantise with `(v/127.5)^2 · sign(v)`). Cell ids are D6 (`earthgrep.grid.unpack`). A reader is
`earthgrep_index.clusters.shard.Shard`. `centroids.f32` = float32 [65,536 × 64] unit rows. `manifest.json` lists
every file's sha256.

## How to rerun

```bash
# Rhode Island, k = 256, public data only (about 1 min), into git-ignored data/sample/
make sample                         # or: make sample-docker  (same thing in the pipeline image)

# Full CONUS build on the bench VM (c4d-highmem-64-lssd); resumable, so after a preemption just run it again
tar of the branch -> ~/ms2/repo.tgz, git sha -> ~/ms2/GIT_SHA, src/index/vm/ms2-build.sh -> ~/ms2/
tmux new -d -s ms2 '~/ms2/ms2-build.sh aef-v1-2024-l40-k65536-<UTC timestamp>'

# the same steps by hand / in the container
python -m earthgrep_index.clusters build  --build-id ID --k 65536 --store gs://earthgrep-dev-layers --scratch /mnt/data/ms2/work
python -m earthgrep_index.clusters verify --build-id ID --k 65536 --store gs://earthgrep-dev-layers --scratch /mnt/data/ms2/work
python -m earthgrep_index.clusters recall --build-id ID --k 65536 --store gs://earthgrep-dev-layers --scratch /mnt/data/ms2/work \
    --recall-regions US-MA US-NJ US-CT US-RI --fracs 0.002 0.004 1.0 --min-cells 200000 655360
docker compose --profile jobs run --rm build --build-id ID --k 65536 --store gs://… --scratch /data/work
```

`EARTHGREP_STORE` (or `--store`) is the only storage setting: a local path or `gs://…`, read through fsspec, so
`s3://` only needs `s3fs` installed. Year, level and source are arguments (`--year 2024 --level 40 --source gcs`)
and are recorded in the build id and manifest.
