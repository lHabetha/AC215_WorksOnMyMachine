# MS3 plan: the simplest way to cover the requirements on our AWS setup

Due: 12 Nov 2026, 10:00 PM ET (branch `milestone3`, full commit hash on Canvas). Written 10 Nov.
Source of the requirements: the course page "Milestone 3: Integration and Deployment".

Status legend: **[have]** exists today, **[small]** under half a day, **[new]** has to be built,
**[verify]** an assumption nobody has checked yet.

## 1. The idea in four lines

- The model we train is the **k-means index** (`earthgrep_index.clusters`), on the Rhode Island sample
  (k = 256, public data, no credentials). It is the same k-means the product's index is built with, at
  small scale (section 7), and the only model we train offline.
- **One SageMaker pipeline** trains it and evaluates it, and logs the run to **W&B**. That one run covers
  "serverless training" and "ML pipeline".
- **One Lambda function** serves the `search` container over the index that pipeline produced. That covers
  "serverless deployment". The real app stays on the VMs.
- Monitoring and the API mostly exist. They need documentation, not code.

Everything is the AWS counterpart of the GCP service the course names. Requirements 1, 3 and 4 say
"or equivalent". **Requirement 2 does not** (section 5).

## 2. Requirement by requirement

| # | Requirement (course wording, shortened) | What covers it | Status |
|---|---|---|---|
| 1a | Experiment tracking with W&B | `wandb.init` in the training step: config (k, seed, sample size, build id, git sha), objective per iteration. The agent benchmark runs (`scripts/bench_wandb.py`) are a second example | **[small]** |
| 1b | Serverless training on Vertex AI or documented equivalent, one logged, reproducible run | SageMaker Training Job running the `index` image with `kmeans` on Rhode Island. Seed 0 and public data make it reproducible | **[new]** |
| 1c | Multi-GPU, if applicable | Not applicable: CPU k-means that trains in seconds. One sentence in the README | **[have]** |
| 2 | Deploy model or API with Cloud Functions or Cloud Run, reachable by the teaching staff, redeploy documented | Lambda container image with a Function URL, serving `search` over the Rhode Island index | **[new]**, needs TF approval |
| 3 | One automated pipeline (Vertex AI Pipelines or equivalent) covering preprocessing, training and/or evaluation | SageMaker Pipeline, two steps: **train** (select, extract, k-means) and **evaluate** (`verify`: recall@50 against exact search) | **[new]** |
| 4 | Logging with Cloud Logging or equivalent, and how to access it | CloudWatch Logs: Lambda and SageMaker write there with no setup. For the VM app: `runlog` JSON logs, `query_runs`, `llm_calls`, traces in the ops bucket, host metrics from the CloudWatch agent | **[have]**, docs **[small]** |
| 5 | Functional API, documented, tested | `search` (`/v1/search`, `/health`) and the public API (`/api/v1`). Tests in `src/search/tests`, `src/api/tests`. Spec in `docs/ms2/api/openapi.yaml` | **[have]**, docs **[small]** |

## 3. Work items

### A. Training run with W&B (requirement 1a)

- [ ] Add optional W&B logging to the k-means step (`--wandb`, same opt-in pattern as `bench.py`):
      config, mean cosine per iteration, final exact objective.
- [ ] Log recall@50 from `verify` to the same W&B run (pass the run id from step to step).
- [ ] Check locally: `make sample` with `--wandb` shows a run in the `earthgrep` W&B team.

### B. Pipeline on SageMaker (requirements 1b and 3)

- [ ] ECR repository and a push of the `index` image (`src/index/Dockerfile`, built from the repo root).
- [ ] An execution role: pull the image, write to one S3 prefix, read the W&B key from Secrets Manager
      (`earthgrep/shared/WANDB_API_KEY`, following the existing naming).
- [ ] `scripts/ms3_pipeline.py`: defines and starts the pipeline.
  - Step 1, **train** (Training Job): `python -m earthgrep_index.clusters kmeans --regions US-RI --k 256
    --source sourcecoop`, output to `/opt/ml/model` so SageMaker uploads it to S3.
  - Step 2, **evaluate** (Processing Job): `... verify` on the output of step 1.
  - **[verify]** that `kmeans` then `verify` work as two separate containers on a small region. If not,
    the fallback is one step that runs `sample` (it does everything) plus a short evaluate step.
  - **[verify]** how the output gets to S3 (`--store` with an `s3://` path, or the local folder that
    SageMaker uploads).
- [ ] One successful execution. Save the execution id and the W&B URL in the README.

### C. Serverless deployment (requirement 2)

- [ ] A small Dockerfile on top of the `search` image: add the AWS Lambda Web Adapter (one `COPY` line, so
      FastAPI runs unchanged) and copy the Rhode Island index from step B into the image.
- [ ] Lambda function from that image, with a Function URL. Access by the existing `X-Internal-Token`
      header; the token goes to the TF.
- [ ] `infra/aws/ms3/deploy.sh`: build, push, update the function. This is the "how to redeploy" document.
- [ ] Check: `curl` on `/health` and one `/v1/search` call against the Function URL.
- **[verify]** that `search` starts on a folder that holds only the Rhode Island build (`make up` does this
  on a laptop, so it should).

### D. Monitoring (requirement 4)

- [ ] `docs/ms3/monitoring.md`: what is logged, and one command per source.
  - Lambda and SageMaker: `aws logs tail <log group> --follow`.
  - VM app: where the service logs, `query_runs`, `llm_calls` and traces live.
  - **[verify]** whether the VM container logs reach CloudWatch or only the ops bucket (`logs/<box>/`).
- [ ] Mention the Grafana dashboard (branch `nic/monitoring-dashboard`) only as far as it is deployed.

### E. API (requirement 5)

- [ ] `docs/ms3/api.md`: endpoints, input and output, one example request each for the Lambda URL and for
      `app.earthgrep.com/api/v1`.
- [ ] Refresh the OpenAPI file and run `make openapi`.
- [ ] An account on `app.earthgrep.com` for the teaching staff (signup is closed, so by invitation).

### F. Submission

- [ ] `README.md`: section "Changes since Milestone 2"; how to reproduce the training run; how to run the
      pipeline; how to deploy; how to call the API.
- [ ] Screenshots in `docs/ms3/screenshots/`: the W&B run, the pipeline execution, the `curl` response.
- [ ] Cut `milestone3`, submit the full commit hash on Canvas.
- [ ] Slides (15 minutes): what we built, why, what is next. Every member can explain every part.

## 4. Order

| When | What |
|---|---|
| 10 Nov | Message to the TF (section 5). A in full. B: image in ECR, role, first pipeline run |
| 11 Nov | B finished. C. Start D and E |
| 12 Nov | Screenshots, README, branch, Canvas, slides |

B and C need AWS permissions for ECR, SageMaker, Lambda and IAM. **[verify]** who has them besides Linus.

## 5. Questions for the TF (send today)

1. Does **unsupervised k-means over pretrained embeddings** count as the training run? We train no
   supervised model: the system is embeddings, an index and an LLM agent.
2. We are on AWS. Are **SageMaker Training and SageMaker Pipelines** accepted as the equivalent of
   Vertex AI?
3. Requirement 2 names Cloud Functions or Cloud Run only. Is a **Lambda function with a public URL**
   accepted? If not, the same container runs on Cloud Run unchanged, but we need a GCP project.
4. Is a **small-region run** (Rhode Island, k = 256) enough, with the full-scale build documented?
5. Is it fine that the **production app stays on VMs** (agent jobs run for minutes and need Redis,
   Postgres and an index in RAM), with the serverless service as a small-scale copy of the search?
6. Our real iteration loop is **tuning the agent** (prompts, seed rules) against a fixed benchmark with
   frozen truth, tracked in W&B. Can that count as the training workflow, in place of or next to k-means?

If the answer to 1 is no, this plan does not hold and the concept probes (`src/probes`) would have to
come back. That is the reason to ask today.

## 6. What this plan does not do

- The pipeline does not update the production index. Rebuilding the 5.35 billion-cell index takes hours on
  a batch VM and stays a separate job.
- No move of the real API to serverless.
- No new monitoring code.

## 7. Why the pipeline runs on a small region

The pipeline trains on Rhode Island with k = 256, not on the data production uses. The reasons:

- **Size.** The full US build is 5.35 billion cells and ran on a large batch VM across 19–20 Oct. The
  index code defaults to a 300 GB memory budget.
- **Iteration speed.** Getting a pipeline to work takes several attempts. At minutes per attempt that is
  an afternoon; at hours per attempt it is two or three tries before the deadline.
- **Fit for a serverless job.** A machine of that size on SageMaker likely needs a quota increase.
  **[verify]**
- **The rubric.** "One successful run is sufficient." It asks that the pipeline exists, runs and is
  logged, not how much data goes through it.
- **Reproducibility.** The sample reads public data with no login, so a TF can rerun it.

**The question to expect: "So the pipeline does not build what production uses?"** The answer: it runs
the same code (`earthgrep_index.clusters`) with different parameters (`--regions`, `--k`). The full-scale
run is already documented, with its objective curve and recall numbers, in [`docs/ms2/model.md`](../ms2/model.md).

Stretch goal, only if time allows: one final run on a larger region (Massachusetts or New England) with a
larger k, so the logged run looks less like a toy. Its duration is not measured.

## 8. The agent benchmark and the pipeline

The agent benchmark (`scripts/bench.py`, 23 queries, tracked in W&B) is the system's real evaluation, and
the loop around it is a kind of fitting: change the agent's internals (prompts, seed rules), run, compare
precision and recall, keep or drop the change. The state of each round is saved: every run records the
build sha, the prompt version, the truth version and the flags (`run.json` and the W&B config), and each
decision is in `docs/agent/experiment-log.md`. What is "fitted" is the prompt and harness at a git commit.
No weights are learned and a person makes each change.

It can run as a serverless job. `bench.py run` is only an HTTPS client of the deployed lab site, and the
truth files are frozen in git, so the job needs internet access, the site password and the W&B key, and
nothing inside the VPC. (An earlier version of this plan said the opposite; that was wrong.)

Why it is still not the training run of this plan:

- **Whether tuning an agent counts as training is the TF's call** (question 6). k-means is the safe answer
  to "which model did you train?".
- **The job would not contain the thing it tests.** The agent runs on the lab VM at whatever branch was
  deployed there; the job only sends prompts and scores the answers. A run is reproducible only together
  with the deployed commit.
- **It is not deterministic**, so two runs of the same commit differ.
- **Each run costs real money** on Luca's own Anthropic key: about $2.5 and 20 minutes for the core set,
  $10–12 and an hour for the full set, against a budget of about $75.
- **It loads shared production.** The lab runs 2 agent jobs at a time because the search box is shared.

Optional, if the k-means pipeline is done early: a second pipeline with one evaluation step that runs the
core set against the lab site and logs to W&B. Requirement 3 allows an evaluation-only pipeline.

## 9. Cost

A few minutes of one CPU instance per pipeline run, a Lambda function with demo traffic, and one image in
ECR: under $5 for the milestone. **[verify]** This is an estimate from list prices, not a measurement.
