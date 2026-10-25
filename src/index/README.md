# index

This package has two parts. Only the first one matters for MS2.

## 1. The MS2 index build (`earthgrep_index/clusters/`, `vm/`)

Builds the CONUS 2024 40 m index that the search service (`src/search`) reads: 5,353,701,161 cells, spherical
k-means with k = 65,536, one file pair per state (`US-MA.bin` + `.offsets`, plus `US-NONE`), `centroids.f32` and a
`manifest.json` with sha256 of every file. Build `aef-v1-2024-l40-k65536-20261019T2342Z` in
`gs://earthgrep-dev-layers/index/l40-2024/`. Write-ups: [`docs/ms2/index-build.md`](../../docs/ms2/index-build.md),
[`docs/ms2/model.md`](../../docs/ms2/model.md).

| file | step |
|---|---|
| `clusters/__main__.py` | CLI: `build`, `kmeans`, `verify`, `sample` (Rhode Island, k = 256, for local search runs and the RI-sample tests) |
| `clusters/tiles.py` | select the AEF tiles; pass 1 per tile: read the 40 m level, drop masked and out-of-band cells, label states, sample, assign the nearest centroid |
| `clusters/regionmap.py` | the regions: 48 states + DC from the Census cartographic boundary file (1:5M), region ids, `US-NONE` |
| `clusters/kmeans.py` | spherical k-means with HNSW assignment and a float64 objective |
| `clusters/shard.py` | pass 2 per state: gather, sort by cluster, write `{REGION}.bin` / `.offsets` |
| `clusters/store.py` | local path or `gs://` storage, resumable done-markers |
| `clusters/verify.py` | offsets, checksums, sampled vectors vs the COGs, state membership, recall vs exact search |
| `vm/ms2-deploy.sh`, `vm/ms2-build.sh` | copy the code to the batch VM and run/resume the build there (`ms2-build.sh` calls `experiments/bench-40m/vm/setup.sh` for the disks; to be moved here) |

```bash
uv run python -m earthgrep_index.clusters sample          # Rhode Island sample index into data/sample/index
uv run python -m earthgrep_index.clusters build --build-id ID --level 40 --k 65536 --store gs://...   # batch VM
uv run python -m earthgrep_index.clusters verify --build-id ID
```

## 2. Legacy: the MS1 kNN service (`app.py`, `exact.py`, `ann.py`, `backend.py`, `layerview.py`)

No longer deployed: its `index` container (health only on eg-core, unused by MS2 search) was removed after MS2. The
`src/index` image is still built, for the `sample`, `kmeans` and `build` jobs. The code stays until PR #9 lands. Its original description follows.

**Milestone:** MS1/MS2 (exact) / MS3 (ANN, superseded by the cluster index)

kNN over one level of embeddings. Two backends behind the same `/knn` API:

- **exact** (`exact.py`): brute force over the memory-mapped layer, int8 → float32 in 1 M-row blocks, one thread per tile. It is the reference every ANN is measured against, and the right choice whenever the layer or region is small enough to scan.
- **faiss** (`ann.py`): one FAISS IVF index per UTM zone (inner product = cosine for unit vectors). The best `rerank × k` candidates are re-scored exactly from the layer on disk, because PQ codes are lossy.

Internal ids are `(tile number << 32) | offset`; results leave the service as packed cell ids (`earthgrep.grid`) plus WGS84 centres.

### Inputs and outputs

- **In:** `data/layers/{year}/l{level}/` (from `ingest`).
- **Out (build):** `data/index/{year}/l{level}/{factory slug}/{zone}.faiss` + `manifest.json`. The manifest records the tile list, and the service refuses an index built for different tiles.
- **Service:** `POST /knn {vector, k, year?, level_m?}` → `{hits: [{cell_id, score, lat, lon}], level_m, exact}`. `GET /health` reports the backend (`exact`, `faiss` or `none`).

Settings (defaults from test 7):
- `EARTHGREP_ANN_M`: level served (80);
- `EARTHGREP_INDEX_BACKEND`: `auto` / `exact` / `faiss`;
- `EARTHGREP_INDEX_FACTORY`: `IVF16384_HNSW32,PQ32`;
- `EARTHGREP_INDEX_NPROBE`: 128;
- `EARTHGREP_INDEX_RERANK`: 10;
- `EARTHGREP_INDEX_MMAP`: true.

### Run

```bash
uv run python -m earthgrep_index build --year 2024 --level 80 [--factory 'IVF{nlist}_HNSW32,PQ16']
uv run uvicorn earthgrep_index.app:app --port 9100
```

### Notes (measured in `docs/feasibility.md` test 7)

- **Re-ranking is essential for PQ.** The top scores of a query are packed within about 0.02 of each other, which is smaller than PQ's error. On California l80, recall@100 for solar seed prototypes is 0.71 (PQ32) without re-ranking and 1.00 with 10× exact re-ranking.
- **Set the HNSW coarse quantizer's `efSearch` to at least nprobe.** With FAISS's default of 16, recall for diffuse queries stopped at 0.79 whatever nprobe was. `FaissIndex` sets it to max(128, nprobe).
- **Turn off polysemous training.** FAISS's factory enables it for PQ, but it only helps Hamming-distance search; it took 6 of 6.1 s of training on a small layer. `build` turns it off.
- **Memory-map the index.** With `mmap=True` a query touches only the lists it probes. On California, peak RAM grew by 0.8 GB instead of 5.1 GB, at the same latency.
- **Search zones in parallel.** FAISS runs a single query on one thread, so the 10 CONUS zones are searched in parallel threads: 26 ms p50 against 118 ms one after another (warm cache).
- **Use an HNSW coarse quantizer.** Adding vectors takes 3.4 µs each, against 13.8 µs with a flat quantizer at 8,192 lists.

### Open

- bbox filtering (returns 501 for now).
- Fine tier and l40 (D3). The ANN tier (l80) and the index parameters are decided in test 7.
