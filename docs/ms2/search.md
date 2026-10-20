# MS2: the search service (`/v1/search`, `/v1/vectors`)

Code: `src/search/earthgrep_search/` (`app.py`, `index.py`, `sites.py`, `vectors.py`, `bench.py`), shared decoding
`earthgrep.aef.decode`. Contract: `earthgrep-agent-mvp-contracts.md` ("Vector space", "Search service"), to be
copied to `docs/ms2/agent-contracts.md`. Runs on `eg-core` behind the search gate (port 9200, `X-Internal-Token`).

> **Status (20 Oct 2026, 05:10 UTC):** built and tested on the laptop with the Rhode Island sample. **Not yet
> deployed to eg-core**, so the numbers on the real index (latency for MA, TX and US, recall on MA and TX,
> `/v1/vectors` timings) are still to be measured. The commands are in [How to measure on eg-core](#how-to-measure-on-eg-core).

## Endpoints

| | |
|---|---|
| `GET /health` | `{status: ok \| loading \| error, component, layer, build_id, loaded}`, always HTTP 200 |
| `POST /v1/search` | `{vector[64], regions: ["US-MA", …] \| ["US"], layer, k_sites ≤ 100, scan_fraction 0.004, min_cells 655360, exclude: [[lon, lat]], merge_m 120}` → `{sites: [{site_id, lon, lat, similarity, cell_count, area_m2, region, bbox}], stats: {mode, regions, clusters_probed, cells_scanned, bytes_read, ms, build_id, processes}}` |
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

  Distinct blocks are fetched in parallel (16 threads), each block at most once at a time.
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

### eg-core, real index (build `aef-v1-2024-l40-k65536-20261019T2342Z`): **pending deploy**

Expected from the index-build measurements (one thread, page cache, c4d):
- **MA:** 664 k cells, 55 ms.
- **TX:** 1.75 M cells, 135 ms.
- **US:** 19.6 M cells, 1.44 s.

eg-core splits the scan over 8 processes but reads from local SSD. The US query reads 19.6 M × 64 B ≈ 1.25 GB, which
from cold SSD (the index copy wrote at 807 MB/s) is the part to watch against the 2 s target.

## How to measure on eg-core

```bash
infra/gcp/deploy.sh eg-core ms2/search             # from a laptop: pull, build, up (data + search profiles)
# on eg-core (gcloud compute ssh eg-core --tunnel-through-iap):
cd /opt/earthgrep/repo
B="sudo docker compose exec -T search python -m earthgrep_search.bench"
$B recall --regions US-MA US-TX --queries 20      | tee docs/ms2/logs/search-recall.txt
sync; echo 3 | sudo tee /proc/sys/vm/drop_caches     # cold page cache for pass 1
$B latency --regions US-MA US-TX US --queries 10 --repeat 2 | tee docs/ms2/logs/search-latency.txt
$B vectors --points 20 --polygons 10 --repeat 2    | tee docs/ms2/logs/search-vectors.txt
```

`recall` scores every cell of TX once for all 20 queries (31 GB from SSD, about a minute). `latency` and `vectors` go
through HTTP inside the container. From an App VM, `curl -H "X-Internal-Token: …" http://eg-core:9200/health`
checks the path through the gate.

## Deviations from the contract and the brief

- **Base branch.** The worktree branches from `origin/ms2/infra` (as asked), so the PR into `milestone2` also carries
  the not-yet-merged `ms2/infra` commits. The index reader is written here (`index.py`), not imported from
  `earthgrep_index.clusters.shard`, because that module is only on `ms2/index-build` (PR #12). Both read the same
  documented format.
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
CPU), `TOP_CELLS` (20,000), `CHUNK_CELLS` (262,144), `VECTORS_SOURCE` (`gcs`), `CACHE_DIR`, `BLOCK_CACHE_RAM` (24),
`BLOCK_CACHE_DISK_GB` (20), `READ_THREADS` (16), `PREFETCH_TILE_INDEX`, `ALLOW_NO_TOKEN`; token
`SEARCH_INTERNAL_TOKEN`.
