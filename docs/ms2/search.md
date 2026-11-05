# MS2: the search service (`/v1/search`, `/v1/change`, `/v1/vectors`)

Code: `src/search/earthgrep_search/` (`app.py`, `index.py`, `sites.py`, `change.py`, `vectors.py`, `bench.py`), shared decoding
`earthgrep.aef.decode`. Contract: `earthgrep-agent-mvp-contracts.md` ("Vector space", "Search service"), to be
copied to `docs/ms2/agent-contracts.md`. Runs on `eg-core` behind the search gate (port 9200, `X-Internal-Token`).

> **Status (20 Oct 2026, 06:00 UTC):** eg-core runs `e81a274`. Measured there on the real index:
> - **Recall passes:** MA 0.997 and TX 0.998 (recall@50), with min 0.96 in both.
> - **US latency misses the 2 s target:** 3.1–3.4 s cold, 2.8 s warm. MA (290 ms) and TX (430 ms) are well inside it.
>
> The slow US scan is CPU thread oversubscription, not disk. Two fixes are committed but not yet deployed, and an
> A/B on eg-core measured them:
> - **BLAS threads:** US scan 2.85 s → 1.0 s warm, MA 210 → 55 ms.
> - **Per-band COG reads:** a cold `/v1/vectors` block takes ~0.65 s instead of up to 5.5 s.
>
> **Update (MS2 freeze, 20 Oct 2026):** both fixes are live: eg-core runs `milestone2` (`500c56f` since
> 20 Oct 20:18 UTC), which contains them. Live `/v1/search` server times from `query_runs` since then: MA ~286 ms, 8 western
> states 864 ms, all of CONUS **1.55–1.96 s** (19.5 M cells, 253–256 clusters). The full bench below was not re-run.
> `500c56f` also fixes a race in the block-cache eviction (#24): with the 20 GB disk cache full, parallel evictors
> deleted each other's files and `/v1/vectors` answered 500.

## Endpoints

| | |
|---|---|
| `GET /health` | `{status: ok \| loading \| error, component, layer, build_id, loaded}`, always HTTP 200 |
| `POST /v1/search` | `{vector[64], regions: ["US-MA", …] \| ["US"], layer, k_sites ≤ 100, scan_fraction 0.004, min_cells 655360, exclude: [[lon, lat]], merge_m 120}` → `{sites: [{site_id, lon, lat, similarity, cell_count, area_m2, region, bbox}], stats: {mode, regions, clusters_probed, cells_scanned, bytes_read, ms, build_id, processes}}` |
| `POST /v1/change` | `{vector[64], layer_from, layer_to, direction: gained \| lost, line_from, line_to, conditions: [{vector, layer: from \| to, min, max}] ≤ 4, regions, k_sites ≤ 100, scan_fraction 0.1, min_cells, exclude, merge_m}` → `{sites: [{site_id, lon, lat, change, score_from, score_to, conditions, cell_count, area_m2, region, bbox}], stats: {…, candidates, capped, joined, below_line, kept, scan_ms, join_ms, ms, build_ids}}` (added 29 Oct, see below) |
| `POST /v1/vectors` | `{points: [{id, lon, lat}] ≤ 500, polygons: [{id, geometry}] ≤ 50, max_cells_per_polygon ≤ 25, layer}` → `{items: [{id, lon, lat, n_cells, vector \| null, valid}], layer, stats}` |
| `POST /search` | the old MS1 stub, still 501 (`scripts/smoke.sh` checks the api's proxy against it) |

Errors: 401 without the right token (every `/v1` route), 422 for bad input (wrong length or all-zero vector, unknown
region, `US-NONE`, `k_sites` > 100, a non-polygon geometry, too many items), 503 while the index loads.

## How `/v1/search` works

1. **Load (once, in a background thread).** The build is `$EARTHGREP_INDEX_DIR/l40-2024/current/` (eg-core:
   `/mnt/index`), or the newest build directory when there is no `current` link (the laptop sample). The service
   reads `manifest.json`, `centroids.f32` (65,536 × 64) and every region's `.offsets`, and checks that each region's
   offsets tile its `.bin` exactly. While this runs, or while the startup script is still copying the index,
   `/health` says `loading` and `/v1/search` answers 503. Then it starts the scan processes (one per CPU, 8 on
   n2d-standard-8).
2. **Plan.** Rank the 65,536 centroids by dot product with the normalised query. Take clusters in that order until
   the cells they hold in the chosen regions reach **max(scan_fraction × cells in those regions, min_cells)**. That
   is the rule recommended in `index-build.md` (0.4 % with a floor of 655,360 cells). `"US"` = every state shard
   except `US-NONE`, and its budget counts all of them together. If the budget covers every cell, the scan is exact
   (`mode: "exact"`).
3. **Scan.** The (region, cluster) blocks are split into contiguous byte ranges of about equal size, one per process.
   Each process reads its blocks through `np.memmap`, asking the kernel to read the next chunk ahead
   (`madvise(MADV_WILLNEED)`). It decodes them with `earthgrep.aef.decode` (the README de-quantisation through a
   256-entry table, then L2-normalisation, the same function `/v1/vectors` uses), scores them by dot product and
   keeps its best 20,000 cells (`EARTHGREP_TOP_CELLS`). The parent merges the lists, breaking ties by cell id.
4. **Sites.** Cell ids (D6) → UTM centres → CONUS Albers (EPSG:5070, metres, so cells merge across UTM zones and
   states). Cells whose centres are within `merge_m` (120 m = 3 cells) of each other, directly or through a chain,
   form one site. A site with any cell within 200 m of an `exclude` point is dropped. Sites are ranked by their best
   cell:
   - `similarity` = the best cell's score; `lon`/`lat` = the best cell's centre (always on the object, unlike a centroid).
   - `site_id` = `l40-2024:<best cell id>`, stable for the same build and query.
   - `cell_count` / `area_m2` count only the cells among the query's best 20,000, not the whole object on the ground.
   - `bbox` covers those cells, each with its half-cell margin.

## How `/v1/change` works (added 29 Oct 2026)

Off by default: the search box answers 501 until `EARTHGREP_CHANGE=1` is set (30 Oct 2026, so it lands without
changing app or dev).

Change queries ("solar farms built between 2018 and 2023", "forest lost since 2020") over two layers of the same
resolution, with the method chosen in the multiyear evaluation (`docs/multiyear-new-england.md` §4, §6.5;
`experiments/multiyear-ne/`). Code: `earthgrep_search/change.py`.

1. **Lines.** The caller sends the query vector and an "is X" line per year (`line_from`, `line_to`), calibrated on
   its seeds in each layer (the evaluation used the 10th percentile of the seeds' cell scores). **gained** = score ≥
   `line_to` in the later year and < `line_from` in the earlier one; **lost** = the reverse.
2. **Anchor scan.** The year in which the cell must be X (`layer_to` for gained, `layer_from` for lost) is planned and
   scanned like `/v1/search`, at `scan_fraction` 0.1 by default, but every cell above that year's line is kept (a
   score floor in `index.scan`, up to `EARTHGREP_CHANGE_MAX_CELLS` = 6 M; `stats.capped` says when the cap was hit).
   A top-k is not enough: the best sites by change are not the best cells by score (see the measurement below).
3. **Join.** The candidates' vectors in the other year are read by cell id. Each (layer, region) gets a row index on
   first use, its cell ids sorted with each one's row in the `.bin`. Building it is one pass over the ids plus a sort:
   6.6 s for Maine (53.5 M cells), 15 s for New England. It is saved under `$EARTHGREP_CACHE_DIR/rowidx/<layer>/
   <build_id>/` (12 bytes per cell, 1.3 GB per New England year) and memory-mapped after that. The lookups and reads
   are split over the scan processes.
4. **Conditions** (optional, up to 4). Each is another concept's vector with a `min` and/or `max` score in one of the two
   years, for queries with two concepts such as "farmland converted to solar since 2018": gained solar plus
   farm_q · v_2018 ≥ the farmland line. A condition on the joined year costs one more dot product per cell. A
   condition on the anchor year reads the anchor vectors of the cells left after the line test.
5. **Rank.** Candidates at or above the other year's line, or failing a condition, are dropped. The `EARTHGREP_CHANGE_TOP_CELLS` (50,000) with
   the largest change are merged into sites as in `/v1/search`, which ranks them by the change at their best cell.
   Each site carries `change`, `score_from` and `score_to` of that cell.

Both layers must be on local disk. A layer the service only reads from S3 on demand (sparse mirror, by cluster) has
no per-cell join, so the request is a 422 that lists the local layers.

**Measurement** (29 Oct 2026, research VM r7i.2xlarge with 8 processes, New England l40-2018 → l40-2023 on local
disk, the solar query and lines of the go/no-go evaluation, seed draw 0):

| | |
|---|---|
| year-2023 cells above the line, all of New England / in the nearest 10 % of clusters | 4.58 M / 4.53 M |
| scanned / kept (below the 2018 line) | 10.7 M cells / 448,177, the same cells as the experiment's full computation |
| top 100 sites vs the experiment's method (c) | the same: 18 new USPVDB facilities, 0 % stable, 80 % on no registry site |
| warm latency | **3.7 s** (scan 2.1 s, join 1.4 s); before the join was parallel, 6.3 s |
| first call | +15 s to build the 2018 row index (once per layer) |
| scan share vs result (in-process sweep) | 3 % of clusters: 42 % of the candidates, 16 of 18 facilities; 10 %: 96 %, 18 of 18; 100 %: 16 s |

**A condition: farmland converted to solar, 2018 → 2023** (same layers and solar lines). The farmland vector is the
2018 mean of 30 NLCD-checked OSM farmland seeds in NY/NJ/PA; the condition's `min` is a percentile of those seeds'
cell scores. USPVDB facilities built 2019–2022 are labelled by their NLCD 2018 cover (108 on crops, pasture or
grassland, 107 on forest, 91 other):

| top 100 sites | new USPVDB farms on farmland (distinct) | new on forest | on no USPVDB site | ms |
|---|---|---|---|---|
| no condition | 4 | 13 | 80 | 3,721 |
| was farmland, min = p1 | 8 | 12 | 76 | 3,694 |
| was farmland, min = p10 | **13** (11 in the top 50) | 6 | 71 | 3,651 |
| was farmland, min = p25 | 12 | 5 | 79 | 3,544 |

On NAIP 2018 vs 2023, 22 of the top 40 sites at p10 are solar farms, at least 4 of them not in USPVDB, nearly all
on former fields. The other 18 are new houses, warehouses, parking lots and gravel pits on former fields. Without the
condition, 9 of the top 40 were solar (go/no-go check, plan §6.5). For 2020 → 2025 the base query is weak (5 new
USPVDB farms in the top 100, against 24 for 2018 → 2023), and the condition lifts farms on farmland from 0 to 2–3. The
2025 layer was weak in every window ending in 2025 [open].

## How `/v1/vectors` works

- **Which cell.** The 40 m cell containing the point, in the UTM zone whose 6° longitude band contains that cell's
  centre. That is the rule the index build applied (D14). `earthgrep.aef.find_tile` instead picks the tile whose
  centre is closest, which differs within ~100 m of a zone edge, so it is not used here.
- **Which bytes.** The tile of that zone whose UTM bounds contain the cell (Google's tile index,
  `aef_index_gcs.parquet`, downloaded once). It is read at its 40 m internal overview (`OVERVIEW_LEVEL=1`,
  2048 × 2048 px), with the row and column computed from the overview's own transform (tiles are south-up). Files come
  from `storage.googleapis.com/alphaearth_foundations` (Google's public files, anonymous HTTPS range reads).
- **Cache.** A COG block is 1024 × 1024 px, with each band stored as its own block. One pixel therefore costs 64
  compressed block reads, and every other pixel of that block is free after that. The cache holds whole blocks as int8
  [1024, 1024, 64] (64 MiB):
  - an LRU of 24 blocks in RAM,
  - in front of an LRU on disk (`search-cache` volume, 20 GB).

  Distinct blocks are fetched in parallel (16 threads), each block at most once at a time. Inside a block, the 64
  bands are requested in parallel (one request per band, 64 in flight).
- **Polygons.** The service takes the 40 m cells whose centres lie inside the polygon, on the grid of the zone of its
  representative point. If more than `max_cells_per_polygon` (≤ 25) qualify, it keeps a sample seeded by the
  geometry, so the same polygon always gives the same vector. The polygon's vector is the normalised mean of the
  decoded valid cells. A polygon smaller than a cell uses the cell under its representative point.
- **Invalid input.** A masked point (`-128`) or a point outside every tile returns `valid: false`, `vector: null`,
  `n_cells: 0`.

## Tests

`uv run pytest src/search` (CI): a synthetic index in the real file format (load checks, the planner rule, exact
scan = brute force with 1 and 2 processes, tie order), sites (merge, exclude, `unpack` = `earthgrep.grid`), vectors
(zone-band rule at the 18/19 boundary, south-up row/col, block cache RAM/disk), the app (token, 422s, 503 while
loading, empty-token refusal). With the RI sample present (`make sample` on the index-build branch → `data/sample/
index/`): load, recall at the serving rule, self-query, the app end to end. `-m network`: **`/v1/vectors` at 12
random RI cell centres returns exactly `decode(stored int8)` of those cells in the index** (passes; 30/30 also
byte-identical int8 in a separate run).

## Measurements

### Laptop, Rhode Island sample (k = 256, 1,785,994 cells): `docs/ms2/logs/search-ri-laptop.txt`

| | |
|---|---|
| recall@50 / @100 at max(0.4 %, 655,360) vs exact, 20 random-cell queries | **1.000 / 1.000** (min 1.0); site overlap@100 1.000 |
| `/v1/search` over HTTP, 8 processes, ~660 k cells scanned, 100 sites | median **35 ms** server, 36 ms client |
| `/v1/vectors` 20 points, blocks on local disk / in RAM | 47 ms / 0.4 ms server; **20/20 equal to the index** |
| `/v1/vectors` 10 polygons × 25 cells, blocks in RAM | 2 ms server |
| block fetch from the laptop (HTTPS, home network) | ~11 s per block when cold (from the first test run) |

These only show that the code path works end to end. The laptop has the RI shard in its page cache, while eg-core
reads from local NVMe and holds 32 GB of RAM against a 385 GB index.

### eg-core, real index (build `aef-v1-2024-l40-k65536-20261019T2342Z`, git `e81a274`)

n2d-standard-8 (8 vCPU, 31 GB RAM), index on 2 × 375 GB local NVMe RAID0, 8 scan processes. "Cold" = page cache
dropped (`echo 3 > /proc/sys/vm/drop_caches`) right before the run.

**Recall** (`logs/search-recall.txt`). 20 random-cell queries per state, the serving rule against an exact scan of
every cell of the state, in-process:

| Region (cells) | Cells scanned (median) | recall@50 mean (min) | recall@100 mean (min) | site overlap@100 mean (min) |
|---|---|---|---|---|
| US-MA (13,328,900) | 660,643 | **0.997** (0.96) | **0.998** (0.98) | 0.994 (0.97) |
| US-TX (429,991,798) | 1,773,970 | **0.998** (0.96) | **0.997** (0.93) | 0.992 (0.89) |

Gate (mean recall@50 ≥ 0.95): **pass**. The exact scans took 3.4 s (MA) and 101 s (TX) for all 20 queries together.

**`/v1/search` latency over HTTP**, 10 queries per region, 100 sites (`logs/search-latency.txt`, and
`logs/search-latency-us-cold.txt` for 5 more US queries starting from a dropped cache):

| Region | Cells scanned | Pass 1 (cold start) median / p90 / max, ms | Pass 2 (same queries, warm) median / p90 / max, ms |
|---|---|---|---|
| US-MA | ~660 k | 289 / 308 / 321 | 279 / 302 / 307 |
| US-TX | ~1.77 M | 434 / 523 / 597 | 388 / 429 / 437 |
| US (49 states) | ~19.6 M (1.25 GB) | 3,124 / 3,409 / 3,568 | 2,818 / 2,924 / 3,004 |
| US, fully cold (first query after the drop) | 19.6 M | 3,576 (5 queries: median 3,398) | 2,778 median |

**Diagnosis.** A warm US query was as slow as a cold one (2.8 vs 3.1–3.4 s), and MA took 280 ms on eg-core against
35 ms for the same number of cells on the laptop. So the time went to CPU, not to the SSD. numpy's wheels use
OpenBLAS, which starts one thread per CPU in every process: 8 scan processes × 8 BLAS threads on 8 vCPUs. The
worker set `OMP_NUM_THREADS=1` only after numpy was already imported, so it had no effect.

**A/B on eg-core** (`logs/search-ab-fixes.txt`). In-process scan, 8 processes, warm, 4 queries each:

| | US-MA | US-TX | US |
|---|---|---|---|
| default OpenBLAS threads, ms | 186–228 | 292–362 | 2,815–2,922 |
| `OPENBLAS_NUM_THREADS=1`, ms | **54–57** | **104–130** | **981–1,164** |

The fix (`index.Scanner` sets `OPENBLAS_NUM_THREADS`/`OMP_NUM_THREADS`/`MKL_NUM_THREADS=1` before it spawns the
workers) is committed. With the cold-cache I/O added (pass 1 − pass 2 was ~0.3–0.6 s for US), a cold US query
should land around 1.5 s. This is to be confirmed after the redeploy.

**`/v1/vectors`** (`logs/search-vectors.txt`). 20 index cell centres spread over random states, and 10 squares of
200–800 m. Two independent samples, each run twice:

| | Pass 1 (blocks not cached) | Pass 2 (cached) |
|---|---|---|
| 20 points (20 distinct blocks) | 11.3 s / 10.8 s | 48 ms / 32 ms (RAM + disk hits) |
| 10 polygons × 25 cells (10–11 blocks) | 6.7 s / 7.3 s | 42 ms / 34 ms |
| points equal to the decoded index vectors | **20/20 and 20/20** | 20/20 and 20/20 |

A cold block took ~5.6 s on average (113 s of fetch time for 20 blocks over 16 threads). GDAL fetched the 64 band
blocks of a window one after another. Reading each band in its own thread (64 in flight) took one block from 0.6–5.5 s
down to ~0.65 s in the A/B (6 blocks: 20.5 s → 5.1 s, read one after another). This is committed
(`BlockCache.band_pool`, `EARTHGREP_BAND_THREADS=64`). The expected cold time for 20 points is then ~1–2 s.

## How to measure on eg-core

```bash
infra/gcp/deploy.sh eg-core ms2/search             # from a laptop: pull, build, up (data + search profiles)
```

Then on eg-core, as root: the script that produced the logs above, `/tmp/eg-bench.sh`, runs these steps in order:

```bash
cd /opt/earthgrep/repo
B="docker compose exec -T search python -m earthgrep_search.bench"
sync; echo 3 > /proc/sys/vm/drop_caches; $B latency --regions US --queries 5 --repeat 2 --seed 1   # cold US
sync; echo 3 > /proc/sys/vm/drop_caches; $B latency --regions US-MA US-TX US --queries 10 --repeat 2
$B recall --regions US-MA US-TX --queries 20      # exact TX = 31 GB from SSD, ~2 min
$B vectors --points 20 --polygons 10 --repeat 2   # then again with --seed 7 (blocks not seen yet)
```

`latency` and `vectors` go through HTTP inside the container; `recall` uses the scan code in-process.

## Deviations from the contract and the brief

- **Latency target.** `e81a274` missed "< 2 s for all of CONUS" (3.1–3.4 s cold, 2.8 s warm). With the BLAS fix
  live, US-wide searches take 1.55–1.96 s in production (server time, `query_runs`); the bench was not re-run.
- **Base branch.** The branch started from `ms2/infra` and has since merged `milestone2` (with #12, #10 and #13), so
  the PR now holds only the search work. The index reader is written here (`index.py`) instead of reusing
  `earthgrep_index.clusters.shard`, which was not on the base branch when this was written. Both read the same
  documented format; switching to one reader is a follow-up.
- **`/health` needs no token** in the app, so the compose health check and the api's probe keep working. It is
  published only on `127.0.0.1:9201`, and through the gate the token is required anyway. It is always HTTP 200 and
  carries `status`/`loaded`.
- **Additive fields:** `stats.build_id`, `stats.processes` in `/v1/search`, and `stats` (cache hits, fetches, ms) in
  `/v1/vectors`.
- **`bytes_read`** is logical (cells × 64 B + ids read × 8 B), not measured disk I/O (readahead reads somewhat more).
- **Site geometry** covers only the query's best 20,000 cells (see above). `exclude` drops a whole site when any of
  its cells is within 200 m of a seed.
- **Limits enforced:** `max_cells_per_polygon` ≤ 25 (422 above); naming `US-NONE` explicitly is a 422.
- **Token:** `SEARCH_INTERNAL_TOKEN`. When it is empty, every `/v1` request is refused unless
  `EARTHGREP_ALLOW_NO_TOKEN=1`. `docker-compose.yml` gives the laptop stack `dev-only-search-token`, and the VMs'
  `.env` sets the real one.
- **Compose (additions only):** a `search-cache` volume at `/cache`, `EARTHGREP_CACHE_DIR`,
  `EARTHGREP_PREFETCH_TILE_INDEX=1` (downloads the 75 MB tile index at start-up rather than on the first
  `/v1/vectors` call), and the token default. The `index` service and search's `depends_on` on it are unchanged,
  although search no longer calls it.

## Settings (`EARTHGREP_*`)

`INDEX_DIR` (default `$DATA_DIR/index`), `LAYER` (`l40-2024`), `INDEX_BUILD` (pin a build), `WORKERS` (0 = one per
CPU), `TOP_CELLS` (20,000), `CHUNK_CELLS` (262,144), `CHANGE_MAX_CELLS` (6,000,000), `CHANGE_TOP_CELLS` (50,000), `VECTORS_SOURCE` (`gcs`), `CACHE_DIR`, `BLOCK_CACHE_RAM` (24),
`BLOCK_CACHE_DISK_GB` (20; both for the default layer's reader), `BLOCK_CACHE_OTHER_RAM` (8 blocks) and
`BLOCK_CACHE_OTHER_DISK_GB` (10: ONE budget shared by the readers of every other layer, older years and other levels;
start-up trims what they left on disk to it), `READ_THREADS` (16), `BAND_THREADS` (64), `PREFETCH_TILE_INDEX`, `ALLOW_NO_TOKEN`; token
`SEARCH_INTERNAL_TOKEN`.

## Search agent v2 additions (P16–P21)

Additive: an MS2 body still runs the MS2 scan. Code: `scanv2.py` (scan rule, best cells, masked scan), `sample.py`
(`/v1/sample`, example cells), `cellcache.py` (cell vectors for LR), `scopes.py` (polygon masks), `bench_v2.py` (E1/E2).

| Setting | Default | Meaning |
|---|---|---|
| `EARTHGREP_SCAN_N_CELLS` | 6,000,000 | n of the scan rule, max(0.6 % of the scope, n); E1 sets it |
| `EARTHGREP_V2_TOP_CELLS` | 100,000 | cap on kept cells (200 per place asked for) |
| `EARTHGREP_CELL_CACHE` | 1,000,000 | cell vectors remembered for LR |
| `EARTHGREP_SCOPES` | off | polygon masks: `/v1/scopes`, `scope_id`; masks under `<index>/.scopes/` |
| `EARTHGREP_SCOPE_MAX_CELLS` / `_MAX_READ_CELLS` | 1 B / 5 B | 422 above these |

With `EARTHGREP_SCOPES=1` a start-up thread builds, once per build, a block grid per region (row numbers sorted by
2.56 km block, `.scopes/<layer>/grid-<build>/`, 4 bytes per cell: ~108 GB for the 27 B-cell world layer, ~20 GB for
the US) and from it the exact region extents (`bounds-<build>.json`, log line "scope extents ready"); it reads every
id three times (world: tens of minutes in the background). A mask then reads only the cells in blocks its polygon
touches, so national parks across the US read a few GB. Until the grids exist, a sampled extent padded by 20 km picks
the touched regions and a missing grid is built inside the request up to 500 M cells (else 422 "retry").

### E1 on the search box (sets n)

Inside the search container, at a quiet hour (it competes with live searches):

    python -m earthgrep_search.bench_v2 latency --regions US-MA US-TX US ALL --users 1 2 4 --queries 8 \
        --drop-caches > /tmp/e1.jsonl      # --drop-caches needs root on the host; otherwise "first" = warm-ish
    python -m earthgrep_search.bench_v2 fit /tmp/e1.jsonl --target-ms 500

`fit` prints, per pass (cold / first / warm) and users at once, the fixed cost, cells/s and the n that keeps the
fitted p90 under 0.5 s; set `EARTHGREP_SCAN_N_CELLS` from the cold, 1-user line (P53). E2 recall:
`bench_v2 recall --vectors q.npy --regions US-MA --rules base lr --k 100 500`.
