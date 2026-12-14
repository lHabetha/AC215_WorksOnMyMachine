# Earthgrep

A search engine for kinds of places on Earth.

Harvard AC215 / APCOMP 215 (MLOps & LLMOps), Fall 2026. Team "Works on my Machine": Linus Habetha, Anthony
Sciola, Luca Grossmann, Nic Bohm and Alvin Ekelund.

**Live app: https://app.earthgrep.com/app2.** Anyone can create an account.

Ask Earthgrep for "golf courses in Massachusetts", "solar farms in Nevada over 100 MW" or "warehouses built in the
Netherlands since 2021". It answers with a map of the places it found. Before showing a place, it has checked an
aerial photo of it. You can then narrow the result, ask follow-up questions or download the list as CSV or JSON.

Under the hood it searches Google DeepMind's AlphaEarth Foundations Satellite Embedding dataset. The dataset
describes every 10 m square of land with a 64-number vector for each year from 2017 to 2025. Places that look and
behave alike on the ground get similar vectors. We did not train a foundation model. We built the system that
makes those vectors searchable: a k-means index over 27.7 billion cells at 40 m, a search service that answers in
seconds, and an agent that turns a question into a search and checks what comes back. Language models plan the
search and look at photos. They never touch the vectors.

Coverage: 581 regions in 49 countries (the US, Canada, Latin America and most of Europe), any year from 2017 to
2025, plus "what changed between two years".

## Contents

- [How it works](#how-it-works)
- [Repository layout](#repository-layout)
- [Prerequisites and setup](#prerequisites-and-setup)
- [Running it locally](#running-it-locally)
- [Deployment](#deployment)
- [Usage and examples](#usage-and-examples)
- [ML workflow and quality gates](#ml-workflow-and-quality-gates)
- [Testing and CI/CD](#testing-and-cicd)
- [Known issues and limitations](#known-issues-and-limitations)
- [Milestone documents](#milestone-documents)
- [Team](#team)
- [Data and attribution](#data-and-attribution)

## How it works

One chat message runs like this:

1. **Plan.** The orchestrator (Claude Sonnet) reads the question and sets the scope: which regions, which year,
   which resolution, or which two years for a change question.
2. **Examples.** It finds known examples of the thing in OpenStreetMap (our own PostGIS copy of the planet) and
   reads their AlphaEarth vectors.
3. **Search.** The search service ranks every cell in the scope by how close it is to the examples. It only reads
   the k-means clusters whose centroids match, so a country-wide search takes seconds.
4. **Check.** A vision model (Claude Haiku) looks at an aerial photo of each top candidate and labels it sure,
   probably or no. Photos come from NAIP in the US, national orthophoto services in Europe, and Sentinel-2, CBERS
   or Esri Wayback elsewhere.
5. **Refine.** The checked labels train a small logistic regression inside the search service, and the search runs again.
6. **Show.** The places go on the map, with tiers by confidence. For power plants in the US, a capacity and
   build-year filter can apply here ("over 100 MW, built after 2018"), from EIA and OpenStreetMap data.

```mermaid
flowchart LR
  user([Browser]) -->|HTTPS| cf[Cloudflare tunnel]
  cf --> api["api: FastAPI /api/v1<br/>serves the web app"]
  api <-->|jobs and events| redis[(Redis)]
  api <-->|accounts, chats, results| pg[(Postgres)]
  redis --> agents["agents: workers<br/>agent loop"]
  agents -->|plan, answer| sonnet[Claude Sonnet]
  agents -->|photo checks| haiku[Claude Haiku]
  agents -->|search, refine, change| search["search service<br/>k-means cluster index"]
  agents -->|examples, areas, power plants| postgis[(PostGIS: OpenStreetMap)]
  agents -->|photos| imagery[Aerial imagery providers]
  search --> nvme[(NVMe: hot regions)]
  search --> s3[(S3: index, change store, cold regions)]
```

Everything runs on AWS in `us-west-2`:

- **API and agent workers:** on Kubernetes (k3s on two VMs).
- **Search service:** on a VM with local NVMe.
- **Postgres, Redis and PostGIS:** on a data VM.
- **Infrastructure:** defined in Pulumi.

The longer version, with wireframes, data flow and a sequence diagram, is the design document
[`docs/ms4/design-document/Earthgrep-MS4-Design-Document.pdf`](docs/ms4/design-document/Earthgrep-MS4-Design-Document.pdf).

## Repository layout

| Folder | What is there |
|---|---|
| [`src/`](src/README.md) | the application, one uv workspace (Python 3.14) with a folder per component |
| `src/api/` | public API `/api/v1` (FastAPI): accounts, chats, jobs, chips, API keys, exports; also serves the web app |
| `src/agents/` | the agent: job worker, agent loop, tool definitions, budgets, evaluation |
| `src/tools/` | what the agent calls: OpenStreetMap queries, imagery router and photos, geocoding, power-plant lookup |
| `src/search/` | search service over the cluster index: search, vectors, refine (logistic regression), change search |
| `src/index/` | index build: k-means training and cell assignment per region |
| `src/common/` | the shared `earthgrep` library: AlphaEarth decoding, regions, settings, job and chat store, SQL migrations |
| `src/frontend/` | web app (Vite, React, TypeScript, MapLibre) |
| `src/ingest`, `labels`, `eval`, `probes`, `mcp` | research tools from the first weeks; not in the serving path (`mcp` is a stub) |
| [`infra/aws/`](infra/aws/README.md) | Pulumi stacks and deploy scripts: network, VMs, data, search, OSM, monitoring, SageMaker pipeline |
| [`infra/k8s/`](infra/k8s/README.md) | Kubernetes manifests (kustomize): API, agent workers, autoscaler |
| `infra/compose/` | Docker Compose overlays for the laptop stack |
| [`scripts/`](scripts/) | end-to-end and smoke tests, the agent benchmark, CI helpers |
| [`docs/`](docs/README.md) | design, decisions (`decisions.md`), testing, milestone write-ups |
| [`experiments/`](experiments/README.md) | finished research (feasibility tests, Experiments 1 to 5); not imported by `src/` |

## Prerequisites and setup

To run and test the code you need:

- [uv](https://docs.astral.sh/uv/) 0.12 or newer. It installs Python 3.14 for you.
- Docker with Compose v2.
- Node 22, only for frontend work.

```bash
git clone https://github.com/lHabetha/AC215_WorksOnMyMachine.git
cd AC215_WorksOnMyMachine
make sync          # install the Python workspace
make check         # ruff, ty and the lock check
make test          # unit and integration tests with coverage
```

Configuration comes from environment variables (`EARTHGREP_*`). [`.env.example`](.env.example) lists them. The
laptop stack below needs none of them. No secret is stored in the repository; the deployed stacks read theirs from
AWS Secrets Manager.

To deploy, you also need:

- an AWS login for the project account: `aws login --profile earthgrep-mgmt`;
- [Pulumi](https://www.pulumi.com/), for infrastructure changes only;
- push rights to this repository, because a release pushes a tag.

## Running it locally

The whole stack runs on one machine without API keys or an AWS login. The agent worker then uses a scripted model
and fake tools, so a question gives the same answer every time.

```bash
make up-v2         # Postgres, Redis, search service, API, agent worker and web app; first build takes a few minutes
```

| URL | What |
|---|---|
| http://localhost:3000/app2 | the web app. A fresh stack first asks for the admin account: shared password `dev`, then any email and password |
| http://localhost:9000/api/v1/health | the public API |
| http://localhost:9200/health | the search service |

```bash
make e2e-v2        # one message through the public API: events, chat rows, cost ledger
make e2e-web       # browser tests with Playwright (once: cd src/frontend && npx playwright install chromium)
make down          # stop the stack
```

## Deployment

There are two sites, each in its own Kubernetes namespace on the same k3s cluster:

| Site | Namespace | What runs there |
|---|---|---|
| https://dev.earthgrep.com/app2 | `eg-dev` | the newest `main`, deployed after each merge |
| https://app.earthgrep.com/app2 | `eg-app` | a tagged release, promoted from dev by hand |

Each namespace has two copies of the API (one per VM) and two to four agent workers. A HorizontalPodAutoscaler
sets the number of workers from their CPU load. Postgres, Redis, PostGIS and the search service run outside the
cluster, so any API copy can answer any request and any worker can take any job.

The day-to-day commands, from a laptop with an AWS login. They reach the VMs through AWS Systems Manager, with no
SSH and no open ports:

```bash
infra/aws/app/deploy.sh status                    # which commit each site runs
infra/aws/app/deploy.sh dev                       # deploy origin/main to dev
infra/aws/app/deploy.sh release                   # promote exactly dev's commit to app, tagged vYYYY.MM.DD
infra/aws/app/deploy.sh rollback v2026.12.04      # put app back on an earlier release
infra/aws/app/deploy.sh k8s-status                # nodes, pods, autoscaler, CPU and memory
infra/aws/app/deploy.sh k8s-scale agents 4        # scale by hand; "auto" hands the workers back to the autoscaler
```

- **Deploy on merge.** An ops runner on the data VM watches `main`. After each merge that changes a file the dev
  stack is built from, it runs `deploy.sh dev`.
- **Promotion to app.** It stays a deliberate step: `release` checks that both VMs run the same dev commit, tags
  it and deploys that tag.
- **Infrastructure.** VMs, network, buckets, roles and DNS are Pulumi stacks under [`infra/aws/`](infra/aws/README.md).
- **Kubernetes details.** Manifests and design: [`infra/k8s/README.md`](infra/k8s/README.md). The rollout and the
  scaling demo with logs: [`docs/ms5/kubernetes.md`](docs/ms5/kubernetes.md).

## Usage and examples

Open https://app.earthgrep.com/app2, create an account and type a question. Some that work well:

| Question | What it shows |
|---|---|
| `golf courses in Massachusetts` | a plain search in one state |
| `solar farms in Rhode Island` | a quick search in a small state |
| `solar farms in Nevada over 100 MW` | a search with the US power-plant filter; click a place to see plant, capacity, build year and source |
| `solar farms built in the Netherlands since 2021` | a change search: places that became solar farms between two years |
| `quarries in Estonia` | a country outside the US, with European aerial photos |

Each answer says how many places were checked and how sure the checks were. Follow-ups work in the same chat
("and in Maine?"). **CSV** and **JSON** under the answer download the result,
with coordinates, tier, check score and the checker's reason for each place, and, after an energy filter, the
capacity columns.

The same agent is available over HTTP. Make an API key in the app (account menu, **API key**), then:

```bash
KEY=eg_...
curl -s https://app.earthgrep.com/api/v1/agent/messages \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"agent": "default", "text": "solar farms in Arizona", "wait_s": 60}'
```

The answer comes in one of two forms:

- **200:** the agent's text and the results as JSON.
- **202:** a `message_id` while the agent is still working. Poll `GET /api/v1/agent/messages/{message_id}?wait_s=60`
  until it is done.

Each key has a hard spending limit of $2. The full description is in [`docs/api-keys.md`](docs/api-keys.md), and
the OpenAPI contract is [`docs/ms2/api/openapi.yaml`](docs/ms2/api/openapi.yaml).

## ML workflow and quality gates

The model we train is the search index itself: k-means (k = 65,536) over the AlphaEarth vectors of every 40 m cell.
Each cell is stored with its cluster, so a query reads only the clusters that can match. Google publishes a new
AlphaEarth year once a year, and each new year needs a retrained index. That retraining runs in two places, and
both have a gate:

- **SageMaker Pipeline** (`infra/aws/pipeline/`): GetData → ValidateData → TrainKMeans → Evaluate → QualityGate →
  Publish to the model registry.
  - ValidateData runs nine fixed checks on the data: shape, unit length, masked rows, coverage and so on.
  - QualityGate passes a model only if the held-out cells' mean cosine to their nearest centroid is at least
    **0.95** on the world-sample scope (0.9 on the small Netherlands scope).
  - The last world-sample run scored 0.9822 and was registered as Approved.
  - EventBridge starts the pipeline every 1 March, after Google's yearly release.
- **The full rebuild** (`infra/aws/recluster/`): retrains on all 27.7 billion cells, on one large EC2 machine,
  because no SageMaker instance on this account has enough memory for that.
  - `gate.py` compares the new build with the live one. File structure and checksums must match the manifest, and
    sampled cells must be byte-identical to the source files and lie inside their regions.
  - Cell counts per region must match the live build. For the November build we accepted a written tolerance of
    4 % for border regions whose outlines had moved.
  - The k-means objective must be at least 0.95 and at most 0.01 below the live build.
  - A build that fails any check cannot be switched in. In November this stopped a wrong build before it reached
    users.

The full numbers and run logs are in [`docs/ms3/README.md`](docs/ms3/README.md#3-ml-pipeline) and
[`docs/ms5/recluster.md`](docs/ms5/recluster.md).

The agent is measured separately, with a benchmark of 23 queries. It scores the precision of the shown places and
the recall against frozen OpenStreetMap truth, tracked in Weights & Biases (`scripts/bench.py`,
[`docs/agent/experiment-log.md`](docs/agent/experiment-log.md)). Every change to the agent loop is
logged there with its effect on precision, recall, time and cost.

## Testing and CI/CD

| What | Where |
|---|---|
| Unit and integration tests, per component | `src/<component>/tests/`, run with `make test` |
| API contract (OpenAPI) check | `make ci-local`, `scripts/ci/` |
| System tests: the stack in Docker, one query end to end, smoke test | `make e2e`, `make smoke`, `make e2e-v2` |
| Browser tests (Playwright) | `make e2e-web` |
| Frontend: types, lint, Vitest, build | `make ci-frontend` |

**Coverage:** 1,176 Python tests pass, with **89.2 %** statement coverage of `src/` (14 Dec 2026, on a machine
without Postgres, so the database tests were skipped; CI runs them too). The floor in `pyproject.toml` is 70 %, and the run fails below it. The per-component figures and
the list of modules with little or no testing are in [`docs/testing.md`](docs/testing.md#coverage).

GitHub Actions (`.github/workflows/`) runs these checks:

- **On a pull request that is ready for review:** lint, types, the lock file, the API contract, a secrets scan and
  the tests with coverage.
- **On a frontend change:** its own frontend checks.
- **On each merge to `main`:** the system test.
- **Every week:** the slow suites (PostGIS and all container images). The browser tests run on manual and
  milestone runs.

Deployment is the ops runner described under [Deployment](#deployment). How we work: every change goes through a
branch and a pull request, `make ci-local` passes before review, and pull requests are squash-merged. Details and
the CI minutes budget: [`docs/testing.md`](docs/testing.md).

## Known issues and limitations

- **What the data can resolve.** The index works at 40 m, so objects much smaller than a few cells get lost:
  single buildings, small rooftop arrays, narrow roads. AlphaEarth is a yearly product, so "when" questions have
  one-year resolution and nothing before 2017.
- **Where it works.** The 49 countries in the index (US, Canada, Latin America and most of Europe). Canada and Latin
  America are read from S3 on demand ("cold"), which makes the first search there slower.
- **The photo check is a model.** Haiku misjudges some places, mostly lookalikes (greenhouses for solar farms,
  parking lots for airports) and places with old or cloudy photos. Results are tiered by how sure the check was,
  and the answer reports the counts. A search checks the top 100 places by default (up to 500), so a question with
  more true answers than that returns a sample, not a census.
- **Power-plant capacities** cover the US only.
  - Registry values (EIA) are exact.
  - Solar farms not in the registry get an estimate from their footprint, which is off by about 20 % in the median
    and is labelled as an estimate.
  - Rooftop solar is not covered.
- **Cost and time.**
  - A typical question costs $0.15 to $0.20 in model calls and takes one to four minutes.
  - Each message has a budget of $1 and 20 minutes.
  - The API answers within 60 s and otherwise returns 202, because Cloudflare cuts requests at 100 s.
- **Memory of the agent workers.** In December, workers were killed for running out of memory during large photo
  checks. A chat then ended with "worker stopped". The limit was raised to 3 GB and glibc and GDAL memory use was
  capped (PR #428). If it happens again, sending the message again works.
- **Single machines.** The search service and the data VM are one machine each. A restart of either pauses searches
  until it is back. The two app VMs have 8 GB each, which bounds the number of workers.
- **Not finished.**
  - The MCP server is a stub, and the early research packages (`ingest`, `labels`, `eval`, `probes`) are not used
    by the product.
  - The frontend has no coverage measurement.
  - The agent workers scale on CPU, not on queue length.
- **CI minutes.** The repository runs on GitHub's free 2,000 minutes a month, so draft pull requests run no CI and
  the slow suites run weekly. `make ci-local` is the check before every review.

## Milestone documents

| Milestone | Entry point |
|---|---|
| MS5 Deployment and final delivery | [`docs/ms5/README.md`](docs/ms5/README.md) |
| MS4 Design and development | [`docs/ms4/README.md`](docs/ms4/README.md), branch `milestone4` |
| MS3 Integration and deployment | [`docs/ms3/README.md`](docs/ms3/README.md), branch `milestone3` |
| MS2 MLOps infrastructure | [`docs/ms2/README.md`](docs/ms2/README.md), branch `milestone2` |
| MS1 Project proposal | [`docs/milestones/ms1/`](docs/milestones/ms1/) |

Design decisions and the reasons for them are numbered in [`docs/decisions.md`](docs/decisions.md).

## Team

| Name | GitHub | Main areas |
|---|---|---|
| Linus Habetha | [@lHabetha](https://github.com/lHabetha) | project lead; AWS infrastructure, index and search, agent, Kubernetes, ML pipeline |
| Anthony Sciola | [@asciola](https://github.com/asciola) | multi-year and change search, API, CI |
| Luca Grossmann | [@LucaGrossmann](https://github.com/LucaGrossmann) | agent benchmark and experiment tracking, tests |
| Nic Bohm | [@nicliambohm](https://github.com/nicliambohm) | monitoring, cost and performance, US power-plant capacities |
| Alvin Ekelund | [@alvinekelund](https://github.com/alvinekelund) | web app and design, API contract |

## Data and attribution

All data we use is public. Sources and licences are listed in [`docs/resources.md`](docs/resources.md).

- "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind." (CC-BY 4.0)
- OpenStreetMap data © OpenStreetMap contributors (ODbL).
- NAIP imagery: USDA Farm Service Agency (public domain).
- Power plants: U.S. Energy Information Administration, EIA-860M (public domain); U.S. Large-Scale Solar
  Photovoltaic Database and U.S. Wind Turbine Database, USGS and LBNL (public domain).
