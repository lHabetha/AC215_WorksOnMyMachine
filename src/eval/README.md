# eval

**Milestone:** MS2 (ANN benchmark) / MS3 (registry evaluation)

Measures what we claim.

- **`ann`:** recall@k and latency of FAISS indexes against exact search on one layer, plus build time and index size (feasibility test 7, D3).
  - **Queries:** the 8 chip-checked solar seeds from test 4 and their mean, plus random cells.
  - **Output:** `data/runs/{run_id}/results.json` and `report.md`, including map and chip links for the top hits.
- **`registry`** (MS3, not implemented yet): precision@k (k = min(100, true sites in the region)), recall and counts per concept and held-out state, against the registries (USPVDB, EIA-860, FAA, MSHA); LLM ablations.

## Run

```bash
uv run python -m earthgrep_eval ann --year 2024 --level 80 --region california --factories 'IVF16384_HNSW32,PQ32' --nprobe 64 128 256 --rerank 0 10
uv run python -m earthgrep_eval registry --concept solar_farm --state TX     # MS3
```

## Open

Buffer distance for matching against registries; which states are held out.
