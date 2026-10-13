# index

**Milestone:** MS2 (exact) / MS3 (ANN)

kNN over one level of embeddings. Two backends behind the same `/knn` API:

- **exact** (`exact.py`): brute force over the memory-mapped layer, int8 → float32 in 1 M-row blocks, one thread per tile. It is the reference every ANN is measured against, and the right choice whenever the layer or region is small enough to scan.
- **faiss** (`ann.py`): one FAISS IVF index per UTM zone (inner product = cosine for unit vectors). The best `rerank × k` candidates are re-scored exactly from the layer on disk, because PQ codes are lossy.

Internal ids are `(tile number << 32) | offset`; results leave the service as packed cell ids (`earthgrep.grid`) plus WGS84 centres.

## Inputs and outputs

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

## Run

```bash
uv run python -m earthgrep_index build --year 2024 --level 80 [--factory 'IVF{nlist}_HNSW32,PQ16']
uv run uvicorn earthgrep_index.app:app --port 9100
```

## Notes (measured in `docs/feasibility.md` test 7)

- **Re-ranking is essential for PQ.** The top scores of a query are packed within about 0.02 of each other, which is smaller than PQ's error. On California l80, recall@100 for prototype queries is 0.29 (PQ16) and 0.68 (PQ32) without re-ranking, and 0.97 (PQ32) with 10× exact re-ranking.
- **Set the HNSW coarse quantizer's `efSearch` to at least nprobe.** With FAISS's default of 16, prototype recall stopped at 0.79 whatever nprobe was. `FaissIndex` sets it to max(128, nprobe).
- **Turn off polysemous training.** FAISS's factory enables it for PQ, but it only helps Hamming-distance search; it took 6 of 6.1 s of training on a small layer. `build` turns it off.
- **Memory-map the index.** With `mmap=True` a query touches only the lists it probes. On California, peak RAM grew by 0.8 GB instead of 5.1 GB, at the same latency.
- **Search zones in parallel.** FAISS runs a single query on one thread, so the 10 CONUS zones are searched in parallel threads: 26 ms p50 against 118 ms one after another (warm cache).
- **Use an HNSW coarse quantizer.** Adding vectors takes 3.4 µs each, against 13.8 µs with a flat quantizer at 8,192 lists.

## Open

- bbox filtering (returns 501 for now).
- Fine tier and l40 (D3). The ANN tier (l80) and the index parameters are decided in test 7.
