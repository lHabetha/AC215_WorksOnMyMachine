# MS5: deployment and final delivery

The final state of Earthgrep, as submitted on `main` for Milestone 5 (due 15 Dec 2026). The project overview, setup,
deployment, usage and known limitations are in the root [`README.md`](../../README.md). This page maps each MS5
requirement to the place in the repository that answers it.

The live app is https://app.earthgrep.com/app2 (release `v2026.12.14`). The newest `main` runs on
https://dev.earthgrep.com/app2.

## Requirement map

| MS5 requirement | Where it is answered |
|---|---|
| App deployed on a Kubernetes cluster | Both sites run on k3s over the two App VMs, one namespace each (`eg-dev`, `eg-app`). Manifests in [`infra/k8s/`](../../infra/k8s/README.md), deploy scripts in [`infra/aws/app/`](../../infra/aws/app/), rollout in [`kubernetes.md`](kubernetes.md) |
| Scaling by hand, with commands and logs | [`kubernetes.md`](kubernetes.md#scaling-demo-manual-up-and-down-then-the-autoscaler): API and workers scaled 2 → 4 → 2, then handed back to the HorizontalPodAutoscaler, with timestamps, pod lists per node and `kubectl top` output |
| CI: unit tests for every container | `ci.yml` runs every component's tests in one `pytest` run on each pull request that is ready for review; `full.yml` rebuilds every container image whose files changed, weekly and on milestone pushes. [`../testing.md`](../testing.md#github-actions) |
| CI: integration tests against the API on every PR | the API tests drive the real FastAPI app through `TestClient` (`src/api/tests/`), and the OpenAPI contract check (`oasdiff`) runs in `ci.yml`. On each merge to `main`, `system.yml` starts the stack in Docker and sends one query through the public API |
| CD: deploy to Kubernetes on merge to `main` | the ops runner on the data VM deploys each merge that touches the dev stack to dev (`deploy.sh dev`, decision D46 in [`../decisions.md`](../decisions.md)); `deploy.sh release` promotes the same commit to app |
| Coverage ≥ 70 % on API and backend code | 89.2 % statement coverage of `src/` on 14 Dec 2026 (1,176 tests), floor 70 % enforced by `pytest --cov`. Per component and the list of modules with little or no testing: [`../testing.md`](../testing.md#coverage) |
| ML workflow: preprocessing, training, evaluation in a pipeline | SageMaker Pipeline GetData → ValidateData → TrainKMeans → Evaluate → QualityGate → Publish ([`../ms3/README.md`](../ms3/README.md#3-ml-pipeline), [`infra/aws/pipeline/`](../../infra/aws/pipeline/README.md)); the world-sample run of 27 Nov in [`recluster.md`](recluster.md#sagemaker-pipeline-at-world-index-size-27-nov) |
| Automated retraining on new data | EventBridge starts the pipeline every 1 March, after Google's yearly AlphaEarth release. The full rebuild of the production index ran in November when the region set changed ([`recluster.md`](recluster.md)) |
| Only models above a threshold are deployed; metrics and thresholds documented | the table below |
| Repository: structure, README with setup, deployment, usage, limitations | root [`README.md`](../../README.md); component overview in [`src/README.md`](../../src/README.md) |

## Validation thresholds

| Where | Metric | Threshold | Last result |
|---|---|---|---|
| SageMaker pipeline, world-sample scope (k = 65,536) | mean cosine of held-out cells to their nearest centroid | ≥ 0.95, else the run fails and nothing is registered | 0.9822, registered as Approved (27 Nov 2026) |
| SageMaker pipeline, Netherlands scope | the same | ≥ 0.9 | 0.9815 (11 Nov 2026) |
| ValidateData (both scopes) | nine fixed data checks: shape, unit length, masked rows, coverage of the scope | all must pass | all passed |
| Production rebuild (`infra/aws/recluster/gate.py`) | structure and checksums, sampled cells against the source files, cells inside their region, cell count per region, k-means objective | all exact, except two written tolerances (cell count ±4 %, 1 in 100,000 sampled cells outside its outline); objective ≥ 0.95 and ≥ live − 0.01 | run v1 stopped by the gate; run v3 passed with the tolerances, objective 0.96915 against 0.96896 live |

The agent itself is not gated by a number, because it is not deterministic and a run costs money. Its quality is
measured with a benchmark of 23 queries: precision of the shown places and recall against frozen OpenStreetMap
truth, tracked in Weights & Biases. See [`../agent/benchmark.md`](../agent/benchmark.md) and
[`../agent/experiment-log.md`](../agent/experiment-log.md).

## What changed since MS4 (3 Dec 2026)

- **app.earthgrep.com on Kubernetes** since 4 Dec (PR #417), next to dev, which moved on 26 Nov.
- **US power-plant capacities** (PR #422, decision D49): a search for power plants can filter by capacity and
  build year ("solar farms in Nevada over 100 MW"). The data comes from EIA-860M, USPVDB, USWTDB and OpenStreetMap,
  25,092 plants in the OSM database, plus a footprint estimate for unregistered solar farms with a median error of
  about 20 %. The place panel and the CSV/JSON export show plant, capacity, build year and source.
  Details: [`energy-capacity.md`](energy-capacity.md).
- **Fixes before the release on 14 Dec:**
  - #426: the Kubernetes deploy script no longer fails on a node that reports no images.
  - #427: the energy load uses the OSM power index (2 min instead of a 46 min table scan).
  - #428: the agent workers get 3 GB and capped malloc and GDAL memory, after they were OOM-killed during large
    photo checks.
  - #429: the search service closes its S3 mirror's files ("Too many open files").
  - #430: the app offers Retry after two minutes without news, not 45 s.

## Screenshots

[`screenshots/`](screenshots/): the quality gate report, the SageMaker run, the recluster timeline, and searches on
dev in two of the countries added in November (Estonia, Lithuania).
