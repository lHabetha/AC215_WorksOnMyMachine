# Earthgrep — team "Works on my Machine"

Harvard AC215 / APCOMP 215, Advanced Practical Data Science (MLOps & LLMOps), Fall 2026.

> **Status (MS3, Nov 2026):** start with [`docs/ms3/README.md`](docs/ms3/README.md): what changed since MS2, each MS3
> rubric item mapped to the code, and how to reproduce, deploy and call everything. The newest build runs at
> https://dev.earthgrep.com/app2 (self-signup open); https://app.earthgrep.com is the release site. Branch `milestone3`.
>
> **MS3 screenshots** (W&B, SageMaker pipeline, Lambda, API, Grafana): [`docs/ms3/screenshots/`](docs/ms3/screenshots/README.md).
>
> Everything below this box describes the **MS2** system (20 Oct 2026, GCP, contiguous US, 2024). Since then the
> system moved to AWS (GCP deleted 26 Oct) and grew to 43 countries and 9 years; see the MS3 file for the current
> state. MS2 material: [`docs/ms2/README.md`](docs/ms2/README.md), [`docs/ms2/ground-truth.md`](docs/ms2/ground-truth.md).

## What Earthgrep is

A search engine for the physical world. You type a kind of place ("golf courses in Massachusetts", "quarries in
Pennsylvania") and get a map of the places in the contiguous US that look most like it, each checked on an aerial image.

It builds on Google DeepMind's **AlphaEarth Foundations Satellite Embedding** dataset: every 10 m patch of land has a
64-number vector per year, and similar places have similar vectors. We do not train a foundation model. For MS2 we
built:

- an **index** of all 5.35 billion 40 m cells of the contiguous US for 2024, clustered with k-means (k = 65,536) and
  split into one file pair per state, searched in 0.3 s per state and ~2 s for the whole country;
- an **AI agent** (Claude Sonnet 5.5 + Haiku 5.5 for image checks) that finds 20–30 example places in OpenStreetMap,
  checks them on NAIP aerial photos, averages their vectors into a query, searches the index and checks the top 100
  results;
- the **serving system** on GCP: two stateless App VMs (web app, API, agent workers), a Core VM (search, queue,
  query log), a Geo VM (PostgreSQL/PostGIS with all US OpenStreetMap), behind a Cloudflare tunnel with no open ports.

The MS1 proposal ([`docs/milestones/ms1/`](docs/milestones/ms1/)) described a broader plan (probes per concept,
change detection, MCP server, Cloud Run/GKE); [`docs/ms2/ground-truth.md`](docs/ms2/ground-truth.md) section 14 lists
what changed and why.

## Repository map

| Folder | What lives there | Runs where | MS2 status |
|---|---|---|---|
| [`src/common/`](src/common/) | `earthgrep` library: AEF decoding, grid, regions, settings, job store (Redis), Postgres helpers + migrations | imported by every component | live |
| [`src/index/`](src/index/) | the **index build** (`earthgrep_index/clusters/`: k-means, two-pass state shards, verify) + `vm/` build scripts; also the legacy MS1 kNN service | build: batch VM (spot); legacy service: eg-core (health only) | build done 19–20 Oct; service legacy |
| [`src/search/`](src/search/) | search service: `/v1/search` over the index, `/v1/vectors` (seed vectors from the AEF COGs) | eg-core | live |
| [`src/tools/`](src/tools/) | the agent's tools: OSM (PostGIS or Overpass), NAIP aerial chips, geocoding, Wikidata, US states | App VMs, inside the agent worker | live |
| [`src/agents/`](src/agents/) | the agent: arq worker, our loop on the Claude API, prompts, budgets, traces, stuck-job sweeper | App VMs | live |
| [`src/api/`](src/api/) | public API `/api/v1` (password session, rate limits, jobs + events) and serving the web app | App VMs | live |
| [`src/frontend/`](src/frontend/) | Alvin's web app (Vite, React, TypeScript, MapLibre), built into the API image | App VMs (via the API) | live |
| [`src/ingest/`](src/ingest/), [`src/labels/`](src/labels/), [`src/eval/`](src/eval/) | MS1-era research CLIs (per-level layers, USPVDB labels, ANN + solar benchmarks) | laptop / batch VM | not in the MS2 serving path |
| [`src/probes/`](src/probes/) | MS1-era research CLI: concept probes (logistic, MLP, seed ensembles; feasibility tests 9–13) | — | not in the MS2 path |
| [`src/mcp/`](src/mcp/) | MCP server (planned) | — | stub |
| [`infra/`](infra/) | **since MS3:** [`infra/aws/`](infra/aws/README.md) (Pulumi, deploy scripts, monitoring); compose overlays per VM; `infra/gcp/` is the retired MS2 setup ([`infra/README.md`](infra/README.md)) | laptop (scripts) → VMs | AWS live; GCP retired 26 Oct |
| [`docker-compose.yml`](docker-compose.yml) | every service, grouped in profiles (`data`, `search`, `app`, `geo`, `jobs`, …) | each VM runs its profiles; `make up` runs all on a laptop | live |
| [`scripts/`](scripts/) | contract check, compose smoke test, laptop and live end-to-end tests (API and browser) | CI / laptop | live |
| [`.github/workflows/`](.github/workflows/) | CI on a minutes budget: one job per PR, slow suites nightly ([`docs/ms2/ci.md`](docs/ms2/ci.md)) | GitHub Actions | live |
| [`docs/`](docs/) | write-ups; **[`docs/ms2/`](docs/ms2/)** is the MS2 material; [`docs/README.md`](docs/README.md) indexes the rest | — | — |
| [`experiments/`](experiments/) | frozen research (feasibility tests, Experiments 1–5, query analysis); not imported by `src/`, not in CI | batch VMs / laptop | frozen |
| [`data/`](data/) | git-ignored local data (`data/sample`, empty in git; `make sample` builds a Rhode Island index there); large data is in `gs://earthgrep-dev-layers/` | — | — |

At the root: `pyproject.toml` + `uv.lock` (uv workspace, Python 3.14, shared ruff/ty/pytest/coverage config),
`Makefile`, `.env.example` (copy to `.env`, never commit values), `.pre-commit-config.yaml`, `.gitleaksignore`,
`CLAUDE.md` (instructions for AI coding agents).

**One query through the code** (details in [`docs/ms2/ground-truth.md`](docs/ms2/ground-truth.md) section 11.2):
browser → `src/api` `create_job` → Redis queue → `src/agents` `worker.run_job` → `harness.Harness.run` → tools
(`src/tools`: `osm_find` on PostGIS, `imagery_chip` from NAIP) → `src/search` `/v1/vectors` + `/v1/search` on eg-core
→ events back to the browser → `query_runs` row in Postgres + trace in the bucket.

## Getting started

Needs uv ≥ 0.12 and Docker (Node 22 for the web app alone).

```bash
make sync      # uv sync --all-packages (Python 3.14 workspace)
make hooks     # once per clone: pre-commit hooks (ruff, ty, lock check, large files, private keys)
make check     # lint + types + lock, as in CI
make test      # unit tests with the coverage floor (70 %); `make test-network` for tests that read real data
make up        # whole stack with a fake agent + fake search (no keys, no data): http://localhost:9000, password "dev"
make e2e       # the same stack, one query through the public API, then down (as in CI)
make smoke     # compose up, health end to end, compose down (as in CI)
```

Cloud deploys (Linus only): [`docs/ms2/README.md`](docs/ms2/README.md) "In the cloud" and [`infra/README.md`](infra/README.md).

## How we work

- Feature branch → pull request into `main` → `make check` + `make test` green → squash merge (since MS2; GitHub
  Actions minutes are used up until 1 Dec 2026, so the checks run locally). `milestoneN` branches are cut from `main`
  at each submission. Nobody pushes directly to `main` or a `milestoneN` branch, no force-pushes (a team rule: branch protection needs GitHub Pro). Details:
  [`docs/ms2/ci.md`](docs/ms2/ci.md).
- Every component has a `pyproject.toml`, a README and tests; services have a Dockerfile.
- Secrets never enter the repo (gitleaks checks the full history in CI); they live in `.env` files on the VMs.
- Decisions: [`docs/ms2/ground-truth.md`](docs/ms2/ground-truth.md) section 15 (MS2, as built) and
  [`docs/decisions.md`](docs/decisions.md) (D1–D15, earlier).

## Team

| Name | GitHub | MS2 |
|---|---|---|
| Linus Habetha | [@lHabetha](https://github.com/lHabetha) | lead; index, infrastructure, search, tools, agent, PostGIS, imagery, integration; deploys |
| Alvin | [@alvinekelund](https://github.com/alvinekelund) | web app (`src/frontend`), API contract 1.1.0 |
| Anthony Sciola | [@asciola](https://github.com/asciola) | ANN index (test 7/8), probes (PR #9) |
| Luca Grossmann | [@LucaGrossmann](https://github.com/LucaGrossmann) | MS2 checklist (PR #11) |
| Nic | [@nicbohm](https://github.com/nicbohm) | |

## Milestones

| Milestone | Due (21:00 ET) | Branch |
|---|---|---|
| MS1 Project proposal | 29 Sep 2026 | — (PDF on Canvas, copy in [`docs/milestones/ms1/`](docs/milestones/ms1/)) |
| MS2 MLOps infrastructure | 20 Oct 2026 | `milestone2` |
| MS3 Integration & deployment | 12 Nov 2026 | `milestone3` |
| MS4 Design & development | 1 Dec 2026 | `milestone4` |
| MS5 Deployment & final delivery | 11 Dec 2026 | `main` |

## Data and attribution

All data is public; sources in [`docs/resources.md`](docs/resources.md). Wherever the data or derived layers are shown:
*"The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind."* (CC-BY 4.0).
OpenStreetMap data © OpenStreetMap contributors (ODbL); NAIP imagery USDA Farm Service Agency (public domain).
