# eval

> **MS2 status: not in the serving path.** Benchmarks from feasibility tests 7–8 (FAISS ANN recall, solar precision vs USPVDB); MS2 recall checks live in `src/index/earthgrep_index/clusters/verify.py` and `src/search` (`bench.py`). It stays for reference and for MS3; the live MS2 system is described in [`docs/ms2/README.md`](../../docs/ms2/README.md).

**Milestone:** MS2 (ANN benchmark, solar baseline vs USPVDB) / MS3 (probes, more concepts)

Measures what we claim.

- **`ann`:** recall@k and latency of FAISS indexes against exact search on one layer, plus build time and index size (feasibility test 7, D3).
  - **Queries:** the 8 chip-checked solar seeds from test 4 and their mean, plus random cells.
  - **Output:** `data/runs/{run_id}/results.json` and `report.md`, including map and chip links for the top hits.
- **`registry`:** precision@k (k = min(100, true sites in the state)), recall by site size and counts per held-out state, for `solar_farm` against USPVDB. It scores every cell of the state exactly and ranks objects; protocol in `docs/decisions.md` D11. It is the baseline the probe has to beat (feasibility test 8). Other concepts and registries, and the LLM ablations, come in MS3.

## Run

```bash
uv run python -m earthgrep_eval ann --year 2024 --level 80 --region california --factories 'IVF16384_HNSW32,PQ32' --nprobe 64 128 256 --rerank 0 10
uv run python -m earthgrep_labels registry --name uspvdb      # once: data/labels/uspvdb/
uv run python -m earthgrep_eval registry --concept solar_farm --states TX NC CO CA
```

## Open

Buffer distance for matching against registries; which states are held out.
