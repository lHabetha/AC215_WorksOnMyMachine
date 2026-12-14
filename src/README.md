# src

The application is one uv workspace (Python 3.14) with a folder per component, plus the web app (`frontend/`, npm).
Each Python component has its own `README.md`, `pyproject.toml` and `tests/`, and the services also have a
`Dockerfile`. Every component imports the shared library in `common/` instead of copying helpers.

State at the final submission (Dec 2026):

| Component | Package | What it does | Status | Where it runs |
|---|---|---|---|---|
| [`api/`](api/) | `earthgrep_api` | public API `/api/v1`: accounts and sessions, chats and jobs, events, chips, files, API keys, exports; serves the built web app | live | Kubernetes, Deployment `api` |
| [`agents/`](agents/) | `earthgrep_agents` | job worker and the agent loop on the Claude API (Sonnet plans and answers, Haiku checks photos), budgets, cost ledger, sweeper, benchmark and eval drivers | live | Kubernetes, Deployment `agents` (2 to 4 copies) |
| [`tools/`](tools/) | `earthgrep_tools` | the agent's tools: OpenStreetMap (PostGIS), imagery router and photos (NAIP, national orthophotos, Sentinel-2, CBERS, Esri Wayback), geocoding, Wikidata, regions, US power-plant lookup | live (library) | inside the agent workers |
| [`search/`](search/) | `earthgrep_search` | search service over the k-means cluster index: `/v1/search`, `/v1/vectors`, `/v1/lr` (refine), `/v1/change`, `/v1/scopes`; hot regions on NVMe, cold regions from S3 | live | search VM |
| [`index/`](index/) | `earthgrep_index` | index build: k-means training and cell assignment per region (`clusters/`), build scripts for the batch VM (`vm/`) | used for every rebuild | build VM, SageMaker |
| [`common/`](common/) | `earthgrep` | shared library: AlphaEarth decoding, grid and levels, regions, settings, run logs, job and chat store, Postgres helpers and SQL migrations | live | everywhere |
| [`frontend/`](frontend/) | (npm) | web app at `/app2` (Vite, React, TypeScript, MapLibre): chat, map, results, place panel, account, exports | live | built into the `api` image |
| [`ingest/`](ingest/) | `earthgrep_ingest` | early layer extraction from the AlphaEarth files | research, not in the serving path | laptop |
| [`labels/`](labels/) | `earthgrep_labels` | USPVDB solar registry download (ground truth for an early test) | research | laptop |
| [`eval/`](eval/) | `earthgrep_eval` | ANN recall and latency benchmark, solar precision against USPVDB | research | laptop |
| [`probes/`](probes/) | `earthgrep_probes` | concept probes (logistic regression, MLP) from the feasibility tests | research | laptop |
| [`mcp/`](mcp/) | `earthgrep_mcp` | MCP server exposing the API as tools | stub | none |

How a message flows: browser → `api` → Redis queue → `agents` (with `tools`) → `search` on the search VM and PostGIS
on the data VM → events back through Redis → `api` → browser. Each job ends as a `query_runs` row in Postgres and a
cost entry in the ledger.

How to run and test it: see the root [`README.md`](../README.md) (`make sync`, `make test`, `make up-v2`) and
[`docs/testing.md`](../docs/testing.md).

## Course template → our folders

The course template ([dlops-io/project-setup-template](https://github.com/dlops-io/project-setup-template)) has one
folder per service. Ours has the same shape under different names:

| Template | Ours |
|---|---|
| `data-collector` | `index/clusters/` (reads the AlphaEarth files), `infra/geo/` (OpenStreetMap import into PostGIS), `infra/aws/osm/` (power-plant data) |
| `data-processor` | `index/` (k-means, per-region shards, verification) and `common/` |
| `model-training` | `index/` k-means, run by the SageMaker pipeline (`infra/aws/pipeline/`) and the full rebuild (`infra/aws/recluster/`) |
| `model-deploy` | `search/` (serves the index) |
| `api-service` | `api/`, with the `agents/` workers and `tools/` |
| `frontend-app` | `frontend/` |
| `deployment` | `infra/aws/` (Pulumi, deploy scripts), `infra/k8s/` (Kubernetes manifests), `infra/compose/` (laptop stack) |
