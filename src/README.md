# src

The application: one uv workspace (Python 3.14) with one folder per component, plus the web app (`frontend/`, npm).
Each Python component has its own `README.md`, `pyproject.toml` and `tests/`; the services also have a `Dockerfile`.
Every component imports the shared library in `common/`. The full tour, file by file, is in
[`docs/ms2/ground-truth.md`](../docs/ms2/ground-truth.md) section 11.2.

State at MS2 (20 Oct 2026, branch `milestone2`):

| component | package | what it does | MS2 status | where it runs |
|---|---|---|---|---|
| [`common/`](common/) | `earthgrep` | shared library: AEF decoding, grid, levels, regions, settings, job store (Redis), Postgres helpers + SQL migrations | live (imported by everything) | everywhere |
| [`index/`](index/) | `earthgrep_index` | **`clusters/`: the MS2 index build** (k-means k = 65,536, two-pass state shards, verification); `vm/`: build scripts for the batch VM. The rest (`app.py`, `exact.py`, `ann.py`) is the legacy MS1 kNN service | build: done (19–20 Oct); legacy service runs on eg-core but only answers health | batch VM (build); eg-core (`index` container) |
| [`search/`](search/) | `earthgrep_search` | `/v1/search` over the cluster index, `/v1/vectors` (seed vectors from the AEF COGs) | live | eg-core (`search` behind `search-gate`) |
| [`tools/`](tools/) | `earthgrep_tools` | the agent's tools: OSM (PostGIS or Overpass), NAIP chips (direct COG reads), geocoding, Wikidata, states | live (library) | App VMs, inside `agents` |
| [`agents/`](agents/) | `earthgrep_agents` | arq worker + our agent loop on the Claude API (Sonnet 5.5 orchestrator, Haiku 5.5 image checks), traces, sweeper | live | App VMs (`agents`) |
| [`api/`](api/) | `earthgrep_api` | public API `/api/v1`: password session, rate limits, jobs + events, chips; serves the built web app | live | App VMs (`api`) |
| [`frontend/`](frontend/) | (npm) | Alvin's web app: password screen at `/`, the app at `/app` | live | built into the `api` image; `worker/` is a future Cloudflare Worker |
| [`ingest/`](ingest/) | `earthgrep_ingest` | MS1-era: per-level int8 layers from the AEF COGs | not in the MS2 path (the index build reads the COGs itself) | laptop / batch VM |
| [`labels/`](labels/) | `earthgrep_labels` | USPVDB solar registry download (ground truth for test 8) | not in the MS2 path | laptop |
| [`eval/`](eval/) | `earthgrep_eval` | ANN recall/latency benchmark (test 7), solar precision vs USPVDB (test 8) | not in the MS2 path | laptop / batch VM |
| [`probes/`](probes/) | `earthgrep_probes` | MS1-era: concept probes (logistic, MLP, seed ensembles) trained on USPVDB or OSM, tests 9–13 | not in the MS2 path (roadmap after MS2) | laptop |
| [`mcp/`](mcp/) | `earthgrep_mcp` | MCP server exposing the API as tools | stub (planned) | — |

How it connects: browser → `api` → Redis queue → `agents` (uses `tools`) → `search` on eg-core and PostGIS on eg-geo
→ events back through Redis → `api` → browser; every job ends as a `query_runs` row in Postgres and a trace file in
the bucket.

How to run it: `make sync`, `make test`, `make up` (root [`README.md`](../README.md)); cloud:
[`docs/ms2/README.md`](../docs/ms2/README.md). A later tidy pass will merge or rename components to match what runs
(e.g. `index` build + `search`), after MS2.

## Course template → our folders

The course template ([dlops-io/project-setup-template](https://github.com/dlops-io/project-setup-template/tree/milestone2))
has one folder per service. Ours has the same shape (`pyproject.toml`, `README.md`, `tests/`, and a `Dockerfile` for
everything that runs as a container; `common` and `tools` are libraries) under different names:

| template | ours | note |
|---|---|---|
| `data-collector` | `index` (`clusters/`: reads the AEF COGs), `infra/geo` (OSM import into PostGIS) | `ingest`, `labels` are the MS1-era collectors |
| `data-processor` | `index` (`clusters/`: k-means, state shards, verification) + `common/earthgrep` | runs as a batch job (`docker compose --profile jobs run --rm build …`) |
| `model-training` | `index` k-means (the MS2 baseline model, [`docs/ms2/model.md`](../docs/ms2/model.md)) | no trained classifier in MS2; `probes` is MS1-era research code (tests 9–13) |
| `model-deploy` | `search` (serves the index on eg-core) | the "model" served is the clustered embedding index |
| `api-service` | `api` (+ `agents` workers, `tools`) | |
| `frontend-app` | `frontend` | built into the `api` image |
| `deployment` | [`infra/`](../infra/) (GCP scripts, compose overlays per VM) | |
| `docker-shell.sh` per container | `make up`, `docker compose run --rm <job>` | one compose file for every container |
| `mcp-service`, `ml-workflow` | `mcp` (stub) | MS3 and later |
