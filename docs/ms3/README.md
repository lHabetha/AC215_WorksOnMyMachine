# MS3: integration and deployment

Earthgrep is a search engine for the physical world. A user types a kind of place in plain words ("golf courses in
Massachusetts", "solar farms built in the Netherlands since 2021"), and Earthgrep returns a map of matching places,
each checked by an AI on an aerial photo. It searches Google DeepMind's AlphaEarth Foundations Satellite Embedding
dataset (one 64-number vector per 10 m of land per year, 2017 to 2025). We train no foundation model: a search is a dot
product over a k-means cluster index, and LLMs plan the search and check results without touching the vectors.

This file is the entry point for MS3 (due Thu 12 Nov 2026, branch `milestone3`). It lists what changed since MS2, maps
each rubric item to the code, and says how to reproduce, deploy and call everything. MS2 material stays in
[`docs/ms2/`](../ms2/).

| Where | What |
|---|---|
| https://dev.earthgrep.com/app2 | the newest build from `main` (agent v2, years, change search, accounts). Self-signup is open. |
| https://app.earthgrep.com/app2 | the product: release `fcd5563` (12 Nov 2026), the same build as dev today |
| https://ops.earthgrep.com | monitoring (Grafana behind Cloudflare Access, email allowlist) |

## What changed since MS2 (20 Oct 2026)

| Area | MS2 | MS3 | Where |
|---|---|---|---|
| Cloud | GCP (3 VMs + Geo VM) | AWS `us-west-2`, all infrastructure in Pulumi; GCP deleted 26 Oct | [`infra/aws/`](../../infra/aws/README.md) |
| Coverage | contiguous US, 2024, 40 m | 43 countries (Americas, Europe), 590 regions, 9 years 2017 to 2025, 40 m + 320 m | [`src/index/`](../../src/index/), D35 in [`decisions.md`](../decisions.md) |
| Agent | one query, one answer | agent v2: a chat with follow-ups, refine (logistic regression on checked places), polygon scopes, five result tiers, files | [`src/agents/earthgrep_agents/v2/`](../../src/agents/earthgrep_agents/v2/), [`docs/agent/`](../agent/README.md) |
| Years | one year | older years and change search ("built since 2018", "farmland turned into solar") from a 4.39 TB change store | [`docs/multiyear-change-store.md`](../multiyear-change-store.md), `src/search/earthgrep_search/history/` |
| Users | one shared password | accounts (email + password), self-signup on dev, invites, reset mail through AWS SES | `src/api/earthgrep_api/`, D21 |
| Imagery | NAIP (US) | router over NAIP, 29 national orthophoto services, CBERS (Brazil), Esri Wayback, Sentinel-2 | [`docs/imagery.md`](../imagery.md), `src/tools/earthgrep_tools/imagery.py` |
| OSM | US, own PostGIS | 43 countries, own PostGIS, monthly rebuild | [`infra/aws/osm/`](../../infra/aws/osm/) |
| Monitoring | logs only | Grafana dashboards, CloudWatch agent on every VM, CloudTrail, GuardDuty, host alarms | [`infra/aws/monitoring/`](../../infra/aws/monitoring/ops.md), D36 |
| Experiment tracking | none | agent benchmark against frozen OSM truth, logged to W&B | §1a below |
| ML pipeline | scripted build jobs | SageMaker pipeline for the yearly k-means retrain | §1b and §3 below |

## Rubric map

| # | Rubric item | Our answer ("or equivalent": AWS instead of GCP) | Section | Screenshot |
|---|---|---|---|---|
| 1 | Experiment tracking + serverless training | W&B (CoreWeave Forge) for the agent benchmark; SageMaker training job for k-means | [1a](#1a-experiment-tracking), [1b](#1b-serverless-training) | [W&B runs](screenshots/wandb-run.png), [W&B table](screenshots/wandb-run-table.png), [training step](screenshots/sagemaker-pipeline.png) |
| 2 | Serverless deployment | AWS Lambda Function URL | [2](#2-serverless-deployment) | [Lambda curl](screenshots/curl-lambda.png) |
| 3 | Automated ML pipeline | SageMaker Pipeline: data → check → train → evaluate → gate → register | [3](#3-ml-pipeline) | [pipeline run](screenshots/sagemaker-pipeline.png) |
| 4 | Monitoring | Grafana at ops.earthgrep.com, CloudWatch, CloudTrail, GuardDuty, JSON logs in S3 | [4](#4-monitoring) | [Grafana](screenshots/grafana-fleet.png) |
| 5 | Working API | public `/api/v1` (OpenAPI 3.1) + search service `/v1/*`, unit, contract and end-to-end tests | [5](#5-api) | [API curl](screenshots/curl-dev.png) |
| 6 | Evidence | screenshots of a tracked run and of the deployed service answering | [Screenshots](#screenshots) | [all, with images](screenshots/README.md) |

## 1a. Experiment tracking

The "model" we tune most is the search agent (prompts, tool rules, how it picks example places). Every change is
measured with a fixed benchmark and logged to W&B, like a training run.

- Benchmark `scripts/bench.py` runs a fixed query set (`scripts/bench_queries.py`: 20 searches in the US and EU, plus
  3 "all x in y" recall queries) against the lab site and scores each answer (decision D37): precision of the shown
  places, recall against held-out OpenStreetMap truth, and precision of Haiku's yes labels.
- Truth is frozen in `scripts/truth/` (`manifest.json` holds the version). Each run logs config (build, prompt
  version, truth version, flags) and metrics to the W&B project `earthgrep/earthgrep-bench`.
- Every run and its keep/drop decision is in `docs/agent/experiment-log.md`.
- Access: the W&B project is on CoreWeave (Forge) and is private. To get access, ask the team. Without access, see the
  screenshots in [`screenshots/`](screenshots/README.md).
- How to reproduce a run: [`infra/aws/lab/README.md`](../../infra/aws/lab/README.md) §4b. In short, on the lab VM:

```bash
uv sync --all-packages --group bench && uv run wandb login     # once; bench = wandb
. infra/aws/lab/bench-env.sh                                   # hosts and the OSM database (secret, never printed)
EG_PASSWORD=... uv run python -u scripts/bench.py run https://luka.earthgrep.com --email you@example.com \
    --prompts bench_queries --core --repeat 2 --max-usd 4 --label my-change --wandb --wandb-entity earthgrep
uv run python scripts/bench.py compare bench-runs/<run A> bench-runs/<run B>   # precision, recall, time, cost
```

What was found and which agent changes were kept: [`docs/agent/findings.md`](../agent/findings.md).

## 1b. Serverless training

The k-means model behind the search index, retrained as a **SageMaker Training Job** (AWS's equivalent of a Vertex AI
custom training job): step `TrainKMeans` of the pipeline in §3. Toy scale on purpose (D39): the Netherlands at 40 m
(about 23 M cells), k = 4,096, instead of the world at k = 65,536.

- Code: [`infra/aws/pipeline/steps/train.py`](../../infra/aws/pipeline/steps/train.py), spherical k-means as in
  [`docs/ms2/model.md`](../ms2/model.md), on 2 M cells drawn with seed 0.
- Container: AWS's scikit-learn image `sagemaker-scikit-learn:1.4-2-cpu-py3`; `steps/requirements.txt` adds wandb.
  Instance `ml.m5.xlarge` (pipeline parameter `InstanceType`), billed per second, nothing runs between runs.
- Tracking: one W&B run per training job in `earthgrep-kmeans` (config: k, seed, sample size, year,
  region, git sha; the objective per iteration). The key is read from Secrets Manager
  (`earthgrep/pipeline/WANDB_API_KEY`).
- Output: `model.tar.gz` (`centroids.npy`, `model.json`) in `s3://earthgrep-pipeline-094028239533-usw2/models/`.
- Job configuration: the `TrainKMeans` step in [`infra/aws/pipeline/pipeline.py`](../../infra/aws/pipeline/pipeline.py)
  (image, instance, hyperparameters k, seed and sample size, W&B secret). Same data and seed give the same centroids,
  up to floating-point noise.
- Reproduce one run: the training job runs as part of the pipeline, so start the pipeline (§3,
  [`infra/aws/pipeline/README.md`](../../infra/aws/pipeline/README.md) runbook step 3).
- Measured on the 2025 data (same scripts, run by hand): 8 iterations, 110 s, objective 0.9816. On AWS (run
  `pzij46ebsb1o`, 11 Nov 2026) the training job took 258 s. Multi-GPU: not applicable, the job is CPU-bound and
  takes minutes.

## 2. Serverless deployment

The model from the pipeline (§3) is deployed as an **AWS Lambda function with a public Function URL** (AWS's
equivalent of Cloud Functions): `eg-kmeans-serve`, code [`infra/aws/pipeline/serve/handler.py`](../../infra/aws/pipeline/serve/handler.py).

- What it serves: the newest **Approved** version in the model registry group `earthgrep-kmeans-nl-40m`. On a cold
  start it reads that version's `model.tar.gz` from S3 (4,096 × 64 centroids, about 1 MB) and keeps it in memory.
  So every green pipeline run is picked up by the next cold start: train → gate → register → serve.
- What it answers: which of the 4,096 k-means clusters ("land types" of the Netherlands at 40 m) an AlphaEarth
  vector is closest to, with the cosine.

| Request | Answer |
|---|---|
| `GET /` | model info: registry version, k, year, region, training objective, held-out mean cosine, S3 path |
| `GET /?cluster=17` | that centroid's 64 numbers (an easy example input) |
| `POST /` `{"vector": [64 floats], "top": 3}` | the `top` nearest clusters and their cosine (the vector is normalised first) |
| `POST /` `{"int8": [64 ints]}` | the same for a raw AEF value, de-quantised as in the dataset README |
| `POST /` `{"vectors": [[...], ...]}` | up to 100 vectors at once |

Bad input answers `400` with `{"error": ...}`; no approved model answers `503`.

Live since 12 Nov 2026, 4:46 PM ET: **https://7nncvll5hocspphijimyx6e7jm0phmbe.lambda-url.us-west-2.on.aws/**
(serves registry version 1 = pipeline run `pzij46ebsb1o`). Answers recorded on 12 Nov:
[`docs/ms3/logs/serverless-curl.txt`](logs/serverless-curl.txt).

```bash
URL=https://7nncvll5hocspphijimyx6e7jm0phmbe.lambda-url.us-west-2.on.aws/   # or: cd infra/aws/pipeline/stack && pulumi stack output serve_url
curl -s "$URL"                                             # model info
V=$(curl -s "$URL?cluster=17" | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["vector"]))')
curl -s -X POST "$URL" -H 'content-type: application/json' -d "{\"vector\": $V, \"top\": 3}"
# {"results": [{"nearest": [{"cluster": 17, "cosine": 1.0}, ...]}], "model_version": 1}
```

- Configuration (Pulumi project `earthgrep-pipeline`, [`infra/aws/pipeline/stack/__main__.py`](../../infra/aws/pipeline/stack/__main__.py)):
  Python 3.12 runtime, 512 MB, 30 s timeout, no extra libraries (pure Python + boto3). Role `eg-kmeans-serve` may
  only list and describe the group's model packages, read the pipeline bucket's `models/` and run data, and write its
  own log group `/aws/lambda/eg-kmeans-serve` (30 days). The URL is public (`AuthType NONE`) so staff can call it; it
  serves a toy model and no user data.
- Redeploy: a code change is `cd infra/aws/pipeline/stack && pulumi up` (Pulumi zips `serve/handler.py`). A new
  model needs no deploy: the next cold start loads it.
- Monitoring: one JSON log line per request in CloudWatch Logs; invocations, errors and duration in CloudWatch
  metrics (`AWS/Lambda`).
- Cost (rough): $0 at our traffic. Lambda's free tier is 1 M requests and 400,000 GB-seconds a month; a request
  takes about 0.05 to 0.5 GB-seconds.
- Tests: `uv run pytest infra/aws/pipeline` (`test_serve.py`: model parsing, nearest cluster against numpy,
  int8 de-quantisation, every error path, model loading with a fake registry).

It does not touch the product. The search box, app VMs and databases never call it.

The product itself runs on EC2: two app VMs (API, agent workers, web app) and one search box with the index on local
NVMe, behind a Cloudflare tunnel with no open inbound ports. Redeploy, from a laptop with an AWS login:

```bash
infra/aws/search/deploy.sh            # search service on the search box <- origin/main (also restarts prod search)
infra/aws/app/deploy.sh dev           # dev.earthgrep.com <- origin/main
infra/aws/app/deploy.sh release       # tag what dev runs, app.earthgrep.com <- that tag
infra/aws/app/deploy.sh status        # what runs where, and /health
```

Details: [`infra/aws/README.md`](../../infra/aws/README.md), [`infra/aws/app/README.md`](../../infra/aws/app/README.md).

## 3. ML pipeline

A **SageMaker Pipeline** (`earthgrep-kmeans-nl-40m`, the AWS equivalent of Vertex AI Pipelines), defined in
[`infra/aws/pipeline/pipeline.py`](../../infra/aws/pipeline/pipeline.py) with the SageMaker Python SDK:

```
GetData -> ValidateData -> TrainKMeans -> Evaluate -> QualityGate -> Publish (model registry, Approved)
                                                               \-> BelowThreshold (run fails)
```

| Step | Type | What it does |
|---|---|---|
| GetData | Processing | newest year in the public AEF index, every tile touching the Netherlands, 40 m cells inside the outline; 5 % held out |
| ValidateData | Processing | 9 fixed checks (shape, masked rows, unit length, coverage of the Netherlands, ...); a failed check stops the run |
| TrainKMeans | Training | §1b |
| Evaluate | Processing | mean cosine of the held-out cells to their nearest centroid (measured: 0.9815) |
| QualityGate | Condition | mean cosine >= `MinMeanCosine` (0.9), else BelowThreshold fails the run |
| Publish | RegisterModel | a new Approved version in the model registry group `earthgrep-kmeans-nl-40m`, with `evaluation.json` attached |

- Schedule: EventBridge Scheduler starts it every 1 March, 9:00 ET, with `Year = 0` (the newest year).
- Publish registers the model. Only the toy Lambda endpoint of §2 loads it; the live search box never changes. A
  real release would point the search box's index build at the approved version.
- AWS resources (bucket, role `eg-pipeline`, registry group, schedule) are a separate Pulumi project
  `earthgrep-pipeline` ([`infra/aws/pipeline/stack/`](../../infra/aws/pipeline/stack/__main__.py)).
- Run it (from a laptop with an AWS login; full runbook in [`infra/aws/pipeline/README.md`](../../infra/aws/pipeline/README.md)):

```bash
cd infra/aws/pipeline/stack && pulumi up && cd -   # once: bucket, roles, registry group, schedule, Lambda
infra/aws/pipeline/sdk.sh upsert                  # create or update the pipeline definition
infra/aws/pipeline/sdk.sh start --wait            # one run, 20-30 min; prints the step table at the end
infra/aws/pipeline/sdk.sh status                  # the latest run's steps, any time
```

- Tests: `uv run pytest infra/aws/pipeline` (the steps on synthetic vectors, the pipeline definition, the Lambda).
- First green run on AWS: `pzij46ebsb1o`, 11 Nov 2026 2:02 PM ET, about 15 min: GetData 303 s, ValidateData 152 s,
  TrainKMeans 258 s, Evaluate 152 s, QualityGate and Publish under 1 s each.

Why a pipeline: Google releases a new AlphaEarth year every year. Each time we pull the new layer, check it,
retrain the k-means index, check its quality and publish it. The production world build is about 2 TB per year
(`src/index/earthgrep_index/clusters/`, `src/search/earthgrep_search/history/build.py`). The pipeline runs the same
steps on a small region, so one run is cheap. It does not touch production.

## 4. Monitoring

- Dashboards: https://ops.earthgrep.com (Grafana). Access by email allowlist with a one-time PIN (Cloudflare
  Access); Grafana checks the Access token itself. Five dashboards, provisioned from
  `infra/aws/monitoring/grafana/dashboards/`: Fleet (every VM: CPU, RAM, disk; bucket sizes), Operations (jobs,
  failures, elapsed time for app and dev), Costs (model spend, AWS spend), Hosts, Security (GuardDuty, CloudTrail).
- Access: Cloudflare Access lets in only emails on our allowlist. The only person outside the team on it is our TF,
  Alyssa (one-time code by email). Other staff who want to log in must contact the team to be added. Without access,
  see [`screenshots/grafana-fleet.png`](screenshots/grafana-fleet.png).
- Metrics: EC2 metrics plus memory and disk from the CloudWatch agent on every VM (SSM association
  `eg-cloudwatch-agent`). 12 host alarms on an SNS topic.
- Logs: every service writes one JSON line per event with a `run_id`
  ([`src/common/earthgrep/runlog.py`](../../src/common/earthgrep/runlog.py)). They are shipped to the ops bucket
  under `logs/app/`, `logs/search/` and `logs/data/` and kept 90 days. Agent traces go to `traces/`.
- Audit: multi-region CloudTrail and GuardDuty, in the Pulumi project `earthgrep-monitoring`
  (`infra/aws/monitoring/stack/`).
- How to read the logs (AWS login, profile `earthgrep-mgmt`, region `us-west-2`):

```bash
aws s3 ls s3://earthgrep-ops-094028239533-usw2/logs/app/          # service logs, one JSON line per event
aws logs tail /aws/lambda/eg-kmeans-serve --since 1h               # the serverless endpoint (§2)
infra/aws/pipeline/sdk.sh status                                   # pipeline steps; step logs in CloudWatch /aws/sagemaker/*
```

- Setup, access and redeploy: [`infra/aws/monitoring/ops.md`](../../infra/aws/monitoring/ops.md). Checks:
  `infra/aws/monitoring/scripts/deploy-ops.sh` ends with `live_verify.py`.

## 5. API

Two layers. The browser and any client talk only to the public API. Only the agent workers hold the token for the
search service.

| Layer | Endpoints | Spec | Code | Tests |
|---|---|---|---|---|
| Public API, `/api/v1` | `GET /health`; `POST /session` (log in, sets a cookie); `POST /jobs` (start a search); `GET /jobs/{id}?after=` (events, results); `GET /chats/{id}`; `GET /chips/{id}`; `GET /usage` | [`docs/ms2/api/openapi.yaml`](../ms2/api/openapi.yaml) (OpenAPI 3.1, v1.3.10, changelog at the top) | `src/api/earthgrep_api/app.py` | `src/api/tests/`; `make openapi` (code vs spec, oasdiff); `make e2e`, `make smoke`, `scripts/e2e_v2.py` |
| Search service (internal, `X-Internal-Token`) | `POST /v1/search` (ranked sites for a query vector), `/v1/vectors` (vectors of example places), `/v1/change` (places that changed between two years), `/v1/lr` (fit and scan a logistic regression), `/v1/scopes` (polygon scopes), `/v1/sample` (background cells) | [`docs/ms2/search.md`](../ms2/search.md), [`docs/multiyear-change-store.md`](../multiyear-change-store.md) | `src/search/earthgrep_search/app.py` | `src/search/tests/` |

A search takes 30 to 200 s (find examples, search, check photos, maybe refine), so it is a job: `POST /jobs` queues it
on Redis, an agent worker runs it, and the client polls the events.

Example calls against dev (an account from the sign-up page; `uuidgen` makes the two ids):

```bash
B=https://dev.earthgrep.com/api/v1

curl -s $B/health
# {"status":"ok","search":"up","layer":"l40-2025","build_id":"aef-v1-2025-l40-k65536-ae-20261026T062643Z","version":"fcd5563"}

curl -s -c jar -H 'Content-Type: application/json' -H 'X-Earthgrep-Client: curl/1' \
  -d '{"email":"you@example.com","password":"..."}' $B/session

curl -s -b jar -H 'Content-Type: application/json' -H 'X-Earthgrep-Client: curl/1' \
  -d "{\"text\":\"golf courses in Rhode Island\",\"conversation_id\":\"$(uuidgen)\",\"client_msg_id\":\"$(uuidgen)\"}" \
  $B/jobs
# 202 {"job_id":"...", ...}

curl -s -b jar "$B/jobs/<job_id>?after=0"
# {"status":"running","last_seq":12,"events":[...]}; repeat with after=<last_seq> until status is done or failed
```

Without a session, `POST /jobs` answers `401 {"error":{"code":"unauthenticated",...}}`. Every `POST` needs the
`X-Earthgrep-Client` header. Each user has an hourly job limit, and dev caps the model spend at $1 per message.

Tests run with `make test` (pytest, coverage floor 70 %) and `make check` (ruff, ty, lock). GitHub Actions minutes are
used up until 1 Dec 2026, so both run locally before every merge.

## Screenshots

In [`screenshots/`](screenshots/). The folder's [README](screenshots/README.md) shows each image under its rubric item.

| File | Shows |
|---|---|
| [`wandb-run.png`](screenshots/wandb-run.png) | the W&B project `earthgrep-bench`: the tracked benchmark runs and their live charts (spend, shown, seconds, recall, precision) |
| [`wandb-run-table.png`](screenshots/wandb-run-table.png) | the results table of one benchmark run in W&B (one row per query and repeat) |
| [`curl-lambda.png`](screenshots/curl-lambda.png) | the serverless model endpoint (§2, Lambda Function URL) answering `curl`: model info (registry version 1, held-out mean cosine 0.98) and a prediction (cluster 17, cosine 1.0) |
| [`curl-dev.png`](screenshots/curl-dev.png) | the deployed product API answering `curl https://dev.earthgrep.com/api/v1/health` (§5) |
| [`sagemaker-pipeline.png`](screenshots/sagemaker-pipeline.png) | the SageMaker pipeline run `pzij46ebsb1o` (`infra/aws/pipeline/sdk.sh status`): all six steps Succeeded |
| [`grafana-fleet.png`](screenshots/grafana-fleet.png) | the Grafana Fleet dashboard at ops.earthgrep.com (§4): every VM's CPU, RAM and disk, bucket sizes |

## Team

| Name | GitHub | MS3 |
|---|---|---|
| Linus Habetha | [@lHabetha](https://github.com/lHabetha) | lead; AWS infrastructure and team access; domain and Cloudflare; index, search, agent harness; SageMaker pipeline, Lambda |
| Luka Grossmann | [@LucaGrossmann](https://github.com/LucaGrossmann) | agent lab, benchmark, experiment tracking |
| Anthony Sciola | [@asciola](https://github.com/asciola) | multi-year and change search (`/v1/change`), API |
| Nic Bohm | [@nicbohm](https://github.com/nicbohm) | monitoring (Grafana, CloudWatch, CloudTrail, GuardDuty) |
| Alvin Ekelund | [@alvinekelund](https://github.com/alvinekelund) | web app (`src/frontend`), API contract |

Attribution: "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind."
(CC-BY 4.0). OpenStreetMap data © OpenStreetMap contributors (ODbL).
