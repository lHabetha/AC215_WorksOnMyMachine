# src

The application: one uv workspace (Python 3.14), one folder per component. Each has its own `README.md`, `pyproject.toml`, `Dockerfile` and `tests/`, and every component imports the shared library in `common/`. Why the split looks like this: [`docs/decisions.md`](../docs/decisions.md) D1–D2.

Status as of 19 Oct 2026 (branch `milestone2`):

| component | what it does | MS2 status | where it runs |
|---|---|---|---|
| [`common/`](common/) | `earthgrep` library: AEF access, levels, cell grid, layers, regions, objects, run logs, config, API schemas | runs in MS2 (imported by everything) | everywhere |
| [`ingest/`](ingest/) | reads the AEF COGs once and writes per-level int8 layers | batch job | build VM (c4d spot), laptop for small regions |
| [`index/`](index/) | builds the 40 m clustered, state-sharded index (`clusters/`, k = 65,536) and serves kNN (`/knn`) | runs in MS2 (service) + batch job (build) | Core VM; build on the build VM (c4d spot) |
| [`search/`](search/) | search phases: candidates from `index`, re-scoring, object growing | MS2 target (stub on `milestone2` until its PR lands) | Core VM |
| [`api/`](api/) | public FastAPI under `/api/v1`; also serves the frontend in MS2 | runs in MS2 | App VMs (behind the Cloudflare tunnel) |
| [`frontend/`](frontend/) | static MapLibre page | runs in MS2, served by the API (a Cloudflare Worker later) | App VMs, via the API (laptop via `make up`) |
| [`labels/`](labels/) | seed places and ground truth (USPVDB registry today; OSM seeds in open PR #9) | batch job | laptop / build VM |
| [`eval/`](eval/) | ANN recall/latency benchmark, solar precision vs USPVDB | batch job | laptop / build VM |
| [`probes/`](probes/) | logistic-regression concept probes | not in MS2 (MS2 queries average the cells inside OSM polygons); real code in open PR #9, planned MS3 | build VM |
| [`tools/`](tools/) | `earthgrep_tools`: async tools for the agent (OSM places via Overpass, Nominatim geocoding, Wikidata, NAIP chips via Planetary Computer, state regions); docs [`docs/ms2/tools.md`](../docs/ms2/tools.md) | runs in MS2 (library, imported by `agents`) | App VMs |
| [`agents/`](agents/) | the MS2 agent harness: LLM planner, seed check, verifier | runs in MS2 (code lands from its own PR) | App VMs |
| [`mcp/`](mcp/) | MCP server exposing the API as tools | stub, planned MS3 | App VMs (planned) |

**Expected changes:**
- `search` and `agents` code lands from their own MS2 PRs; the table will be updated once it does. Machines and compose profiles: [`infra/README.md`](../infra/README.md).
- Folder renames come in a later pass, after the MS2 code is merged.

How to run it: `make sync`, `make test`, `make up` (root [`README.md`](../README.md)); the MS2 runbook will be [`docs/ms2/README.md`](../docs/ms2/README.md).
