# Earthgrep: team "Works on my Machine"

Harvard AC215 / APCOMP 215, Advanced Practical Data Science (MLOps & LLMOps), Fall 2026.

Earthgrep is a search engine for the physical world. You type a kind of place ("golf courses in Massachusetts",
"solar farms built in the Netherlands since 2021"). Earthgrep returns a map of matching places. An AI checks each
place on an aerial photo.

Earthgrep searches Google DeepMind's AlphaEarth Foundations Satellite Embedding dataset. The dataset has one
64-number vector for each 10 m of land, for each year from 2017 to 2025. Similar places have similar vectors. We do
not train a foundation model. A search is a dot product over a k-means cluster index. LLMs plan the search and check
the results, but they never touch the vectors.

| Site | What runs there |
|---|---|
| https://app.earthgrep.com/app2 | the product, release `c5c6fc4` (17 Nov 2026) |
| https://dev.earthgrep.com/app2 | the newest build from `main`, deployed after each merge. Self-signup is open. |
| https://ops.earthgrep.com | monitoring (Grafana, email allowlist) |

## Milestone 4

**Start with [`docs/ms4/README.md`](docs/ms4/README.md).** It maps each MS4 item to the code and says how to run the
whole app on one machine.

| MS4 item | Where |
|---|---|
| Application design document | [`docs/ms4/design-document/Earthgrep-MS4-Design-Document.pdf`](docs/ms4/design-document/Earthgrep-MS4-Design-Document.pdf): wireframes, user flow, architecture, data flow, sequence diagram, API table, code layout (Markdown version: [`docs/ms4/design.md`](docs/ms4/design.md)) |
| APIs and frontend, in containers | `make up-v2`: web app at http://localhost:3000/app2, API at http://localhost:9000; screenshots in [`docs/ms4/screenshots/`](docs/ms4/screenshots/README.md) |
| CI | GitHub Actions in [`.github/workflows/`](.github/workflows/): build, lint, types, API contract, secrets scan, tests with coverage |
| Automated tests | unit, integration and system tests, including browser tests with Playwright (`make e2e-web`) |
| Test documentation | [`docs/testing.md`](docs/testing.md) |

## Milestone 3

**Start with [`docs/ms3/README.md`](docs/ms3/README.md).** It maps each MS3 rubric item to the code and gives the
commands to reproduce, deploy and call everything. Screenshots: [`docs/ms3/screenshots/`](docs/ms3/screenshots/README.md).

Two services need an invite. Grafana (ops.earthgrep.com) lets in our TF, Alyssa, and the team; other staff must ask us
to be added. The W&B project is on CoreWeave (Forge); ask us for access. Without access, the screenshots show both.

| MS3 item | Our answer (AWS instead of GCP) | How to run it |
|---|---|---|
| Experiment tracking | W&B (CoreWeave Forge), project `earthgrep/earthgrep-bench`: the agent benchmark against frozen OpenStreetMap truth | [§1a](docs/ms3/README.md#1a-experiment-tracking) |
| Serverless training | SageMaker Training Job (k-means), step `TrainKMeans` of the pipeline | [§1b](docs/ms3/README.md#1b-serverless-training) |
| Serverless deployment | AWS Lambda with a public Function URL that serves the newest approved model | [§2](docs/ms3/README.md#2-serverless-deployment) |
| ML pipeline | SageMaker Pipeline: get data, check data, train, evaluate, quality gate, register | [§3](docs/ms3/README.md#3-ml-pipeline) |
| Monitoring | Grafana dashboards, CloudWatch metrics and alarms, JSON logs in S3, CloudTrail, GuardDuty | [§4](docs/ms3/README.md#4-monitoring) |
| Working API | public `/api/v1` (OpenAPI 3.1) and the internal search service `/v1/*`, with unit, contract and end-to-end tests | [§5](docs/ms3/README.md#5-api) |

### What changed since MS2 (20 Oct 2026)

- Cloud: GCP to AWS (`us-west-2`). All infrastructure is in Pulumi. GCP was deleted on 26 Oct.
- Coverage: from the contiguous US in 2024 to 49 countries (581 regions, after the November 2026 recluster) and 9 years (2017 to 2025).
- Agent v2: a chat with follow-up questions, refinement with logistic regression on checked places, polygon
  scopes, result tiers and file downloads.
- Years and change: search in older years, and change search ("built since 2018") from a 4.39 TB change store.
- Accounts: email and password, self-signup, invites and password reset mail (AWS SES).
- Imagery: NAIP, 29 national aerial photo services, CBERS, Esri Wayback and Sentinel-2, picked per place.
- New for MS3: W&B tracking, the SageMaker pipeline and training job, the Lambda endpoint and Grafana monitoring.

The full table is in [`docs/ms3/README.md`](docs/ms3/README.md#what-changed-since-ms2-20-oct-2026). MS2 material
stays in [`docs/ms2/`](docs/ms2/README.md).

## Repository map

| Folder | What is there |
|---|---|
| [`src/common/`](src/common/) | the `earthgrep` library that every component imports: AEF decoding, regions, settings, run logs, job store |
| [`src/index/`](src/index/) | the index build: k-means clusters per region (`earthgrep_index/clusters/`) |
| [`src/search/`](src/search/) | search service: `/v1/search`, `/v1/vectors`, `/v1/change`, `/v1/lr`, `/v1/scopes` |
| [`src/agents/`](src/agents/) | the agent (Claude): worker, loop, prompts, budgets, evaluation rules (`v2/evals/`) |
| [`src/tools/`](src/tools/) | the agent's tools: OpenStreetMap (PostGIS), aerial photos, geocoding, Wikidata |
| [`src/api/`](src/api/) | public API `/api/v1` (accounts, jobs, chats, chips, usage); serves the web app |
| [`src/frontend/`](src/frontend/) | web app (Vite, React, TypeScript, MapLibre) |
| `src/ingest/`, `labels/`, `eval/`, `probes/`, `mcp/` | MS1 research tools and a stub; not in the serving path |
| [`infra/aws/`](infra/aws/README.md) | Pulumi stacks and deploy scripts: VMs, network, data, search, OSM, lab, monitoring, SageMaker pipeline and Lambda (`pipeline/`) |
| [`scripts/`](scripts/) | benchmark with W&B upload (`bench.py`), end-to-end and smoke tests, API contract check |
| [`docs/`](docs/README.md) | write-ups and decisions (`decisions.md`); `docs/ms4/` is this milestone |
| [`experiments/`](experiments/README.md) | finished research (feasibility tests, Experiments 1 to 5, multi-year New England); not imported by `src/` |

`infra/README.md` and `infra/gcp/` are the retired MS2 setup on GCP.

## Getting started

You need uv 0.12 or newer and Docker.

```bash
make sync      # install the Python 3.14 workspace
make check     # ruff, ty, lock check
make test      # unit tests, coverage floor 70 %
make ci-local  # everything the per-PR CI job runs, before you push (docs/testing.md)
make up        # the whole stack on a laptop with a fake agent and fake search: http://localhost:9000, password "dev"
make e2e       # one query through the public API on that stack
make up-v2     # the same stack with the chat app: http://localhost:3000/app2 (scripted agent, no keys needed)
make e2e-web   # browser tests (Playwright) of the chat app on that stack
```

Deploys need an AWS login and go through [`infra/aws/`](infra/aws/README.md). The commands are in
[`docs/ms3/README.md`](docs/ms3/README.md#2-serverless-deployment).

## How we work

- Each change is a branch and a pull request into `main`. `make ci-local` must pass before you push; draft PRs get no
  CI, and marking a PR ready for review runs GitHub Actions once. Then the PR is squash-merged. Actions runs on a
  monthly minutes budget of 2,000; [`docs/testing.md`](docs/testing.md) has the suites, the workflows and the
  budget.
- A `milestoneN` branch is cut from `main` at each submission. Nobody pushes to `main` or a milestone branch directly.
- Secrets live in AWS Secrets Manager, never in the repo (gitleaks checks it).
- Decisions are in [`docs/decisions.md`](docs/decisions.md).

## Team

| Name | GitHub | MS3 |
|---|---|---|
| Linus Habetha | [@lHabetha](https://github.com/lHabetha) | lead; AWS infrastructure and team access; domain and Cloudflare; index, search, agent harness; SageMaker pipeline, Lambda |
| Luka Grossmann | [@LucaGrossmann](https://github.com/LucaGrossmann) | agent lab, benchmark, experiment tracking |
| Anthony Sciola | [@asciola](https://github.com/asciola) | multi-year and change search, API |
| Nic Bohm | [@nicbohm](https://github.com/nicbohm) | monitoring |
| Alvin Ekelund | [@alvinekelund](https://github.com/alvinekelund) | web app, API contract |

## Milestones

| Milestone | Due | Branch |
|---|---|---|
| MS1 Project proposal | 29 Sep 2026 | none (PDF in [`docs/milestones/ms1/`](docs/milestones/ms1/)) |
| MS2 MLOps infrastructure | 20 Oct 2026 | `milestone2` |
| MS3 Integration and deployment | 12 Nov 2026 | `milestone3` |
| MS4 Design and development | 1 Dec 2026 | `milestone4` |
| MS5 Deployment and final delivery | 11 Dec 2026 | `main` |

## Data and attribution

All data is public. Sources: [`docs/resources.md`](docs/resources.md). "The AlphaEarth Foundations Satellite
Embedding dataset is produced by Google and Google DeepMind." (CC-BY 4.0). OpenStreetMap data © OpenStreetMap
contributors (ODbL). NAIP imagery: USDA Farm Service Agency (public domain).
