# src

The application: one uv workspace (Python 3.14), one folder per component. Each has its own `README.md`, `pyproject.toml`, `Dockerfile` and `tests/`, and every component imports the shared library in `common/`. Why the split looks like this: [`docs/decisions.md`](../docs/decisions.md) D1–D2.

Status as of 19 Oct 2026 (branch `milestone2`):

| component | what it does | MS2 status | where it runs |
|---|---|---|---|
| [`common/`](common/) | `earthgrep` library: AEF access, levels, cell grid, layers, regions, objects, run logs, config, API schemas | runs in MS2 (imported by everything) | everywhere |
| [`ingest/`](ingest/) | reads the AEF COGs once and writes per-level int8 layers | batch job | batch VM (laptop for small regions) |
| [`index/`](index/) | builds the vector index and serves kNN (`/knn`: exact and FAISS backends; the clustered index is being built tonight) | runs in MS2 (service) + batch job (build) | serving VM; build on batch VM |
| [`search/`](search/) | search phases: candidates from `index`, re-scoring, object growing | stub today (returns 501); MS2 target | serving VM |
| [`api/`](api/) | public FastAPI; the only service the frontend and MCP talk to | runs in MS2 (skeleton: `/health`, `/search` forwards to `search`) | serving VM |
| [`frontend/`](frontend/) | static MapLibre page behind nginx | runs in MS2 | serving VM (laptop via `make up`) |
| [`labels/`](labels/) | seed places and ground truth (USPVDB registry today; OSM seeds in open PR #9) | batch job | laptop / batch VM |
| [`eval/`](eval/) | ANN recall/latency benchmark, solar precision vs USPVDB | batch job | laptop / batch VM |
| [`probes/`](probes/) | logistic-regression concept probes | stub on `milestone2`; real code in open PR #9 | batch VM |
| [`agents/`](agents/) | LLM planner, seed check, verifier | stub, planned MS3 | serving VM |
| [`mcp/`](mcp/) | MCP server exposing the API as tools | stub, planned MS3 | serving VM |

**Expected changes:**
- Tonight's MS2 build may merge `index` and `search` and put the agent inside `api`; the table will be updated once that code lands.
- Folder renames come in a later pass, after the MS2 code is merged.

How to run it: `make sync`, `make test`, `make up` (root [`README.md`](../README.md)); the MS2 runbook will be [`docs/ms2/README.md`](../docs/ms2/README.md).
