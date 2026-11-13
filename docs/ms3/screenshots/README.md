# MS3 screenshots

Evidence for each MS3 rubric item. Taken 12 Nov 2026. How to reproduce each one is in [`../README.md`](../README.md)
(section numbers below).

## 1. Experiment tracking (W&B) and serverless training (SageMaker)

The W&B project `earthgrep-bench` (CoreWeave Forge): the tracked agent benchmark runs and their charts (§1a).

![W&B project with the tracked benchmark runs](wandb-run.png)

The results table of one benchmark run: one row per query and repeat (§1a).

![W&B results table of one run](wandb-run-table.png)

The serverless training job is the `TrainKMeans` step of the SageMaker pipeline in section 3 below (§1b).

## 2. Serverless deployment (AWS Lambda)

The Lambda Function URL serves the newest approved k-means model from the SageMaker model registry. `curl` gets the
model info (registry version 1, held-out mean cosine 0.98) and a prediction (§2). Plain-text copy:
[`../logs/serverless-curl.txt`](../logs/serverless-curl.txt).

![curl to the Lambda Function URL](curl-lambda.png)

## 3. Automated ML pipeline (SageMaker Pipelines)

Pipeline run `pzij46ebsb1o`: get data, check data, train, evaluate, quality gate, register. All six steps Succeeded (§3).

![SageMaker pipeline run, all steps Succeeded](sagemaker-pipeline.png)

## 4. Monitoring (Grafana)

The Fleet dashboard at https://ops.earthgrep.com: CPU, RAM and disk of every VM, and bucket sizes (§4).

![Grafana Fleet dashboard](grafana-fleet.png)

## 5. Working API

The deployed product API answers `curl https://dev.earthgrep.com/api/v1/health` (§5).

![curl to the dev API health endpoint](curl-dev.png)
