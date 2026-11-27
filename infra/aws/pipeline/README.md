# SageMaker pipeline: yearly k-means retraining (toy scale)

AC215 MS3 items 1 (serverless training + experiment tracking) and 3 (an automated ML workflow), on AWS instead of
Vertex AI (GCP is retired, `docs/decisions.md` D39).

**What it is.** The search index is a k-means model over AlphaEarth (AEF) embeddings. Google publishes a new AEF year
about once a year, and each new year means the same work: pull the year, check it, retrain k-means, evaluate,
publish. This pipeline is that workflow as a SageMaker Pipeline, **at toy scale**: the Netherlands instead of the
world, k = 4,096 instead of 65,536. The production world build (`src/index`, 4 TB) is not run this way.

**What it is not.** Publish only registers the model. Only the toy Lambda endpoint below loads it: the live search
box reads its own index from the data bucket and never this registry, so a run cannot change the product.

```
GetData -> ValidateData -> TrainKMeans -> Evaluate -> QualityGate -> Publish (registry, Approved)
                                                               \-> BelowThreshold (run fails)
```

| Step | SageMaker type | Script | What it does | Output |
|---|---|---|---|---|
| GetData | Processing | `steps/fetch.py` | Newest year in the public AEF index (or `Year`), every tile touching the Netherlands, 40 m overview, cells inside `netherlands.geojson` (Natural Earth), unmasked, in the tile's own UTM band; 5 % held out | `train.npy`, `holdout.npy` (int8 [n, 64]), `meta.json` |
| ValidateData | Processing | `steps/validate.py` | 9 fixed checks: shape and type, enough cells, held-out size, counts, unit length, no masked rows, not constant, covers the Netherlands (cells x 0.0016 km² vs 37,026 km²), year | `validation.json`; a failed check fails the run |
| TrainKMeans | Training | `steps/train.py` | Spherical k-means (same algorithm as the index, `docs/ms2/model.md`) on 2 M cells, k = 4,096; every iteration logged to W&B | `model.tar.gz`: `centroids.npy`, `model.json` |
| Evaluate | Processing | `steps/evaluate.py` | Mean cosine of the held-out cells to their nearest centroid, plus spread and cluster use | `evaluation.json` |
| QualityGate | Condition | | `mean_cosine >= MinMeanCosine` (0.9) | |
| Publish | RegisterModel | | New version in model package group `earthgrep-kmeans-nl-40m`, status Approved, `evaluation.json` attached | model package version |
| BelowThreshold | Fail | | Stops the run with the measured value | |

Every job runs on one `InstanceType` (default `ml.m5.xlarge`, 4 vCPU, 16 GB). Parameters: `Year` (0 = newest), `K`
(4096), `SampleSize` (2,000,000), `MinMeanCosine` (0.9), `InstanceType`. A yearly EventBridge
schedule (1 March, 9:00 ET) starts it with `Year = 0`.

**Measured here (10 Nov 2026, 2025 data, the same scripts on a 4-vCPU container):** 24 tiles, 23,139,219 cells
(coverage 1.00 of the outline), every check passed; k-means stopped after 8 iterations (110 s) at objective 0.9816;
held-out mean cosine 0.9815, 5th percentile 0.958, all 4,096 clusters used.

**First green run on AWS:** `pzij46ebsb1o` (11 Nov 2026, 2:02 PM ET, `ml.m5.xlarge`), about 15 min: GetData 303 s,
ValidateData 152 s, TrainKMeans 258 s, Evaluate 152 s, QualityGate and Publish under 1 s each.

Where things live: bucket `earthgrep-pipeline-094028239533-usw2` (`code/`, `models/earthgrep-kmeans-nl-40m/<job>/`,
run data under `earthgrep-kmeans-nl-40m/<run>/`, deleted after 30 days); logs in CloudWatch under
`/aws/sagemaker/ProcessingJobs` and `/aws/sagemaker/TrainingJobs`; W&B project `earthgrep-kmeans` (in the org of the stored API key).
Rough cost per run: under $1 (about 40 instance-minutes, list prices).

## World sample scope (MS5, 27 Nov 2026)

`--scope americas-europe` builds a second pipeline, `earthgrep-kmeans-americas-europe-40m`, with the same six steps
at world-index size: k = 65,536 (as the live index), trained on a random sample of the data the world index is built
from. GetData picks `Tiles` (300) random AEF tiles of the year from two boxes around the index's 581 regions (the
Americas, Europe; `steps/fetch.py` `SCOPES`), and keeps a random `CellFrac` (3 %) of each tile's unmasked in-band
40 m cells, so the sample comes from every part of the area. ValidateData skips the Netherlands coverage check and
instead checks that at least 60 % of the picked tiles gave cells (ocean tiles give none). SampleSize is 10,000,000,
MinMeanCosine 0.95 (the world build's own gate), every job on one `ml.m5.24xlarge` (96 vCPU, 384 GB, quota 1 each
for processing and training, approved 26 Nov).

Measured in a 4-vCPU container (27 Nov): 3 of the 11,307 candidate tiles, 196,041 cells (fetch 11 s); one
assignment pass of 100,000 cells to 65,536 centroids takes 6.5 s, so one k-means iteration over 10 M cells is about
11 min on 4 vCPU and roughly 1 min on the 96-vCPU job (rough).

**First run on AWS:** `qblgrxk63o44` (27 Nov 2026, 12:52 AM ET, `ml.m5.24xlarge`), Succeeded, about 2 h 20 min:
GetData 753 s, ValidateData 152 s, TrainKMeans 7,126 s (slower than the estimate above), Evaluate 303 s, QualityGate
and Publish under 1 s each. Rough cost: about $13–15 (list prices). `infra/aws/pipeline/results.sh [execution]` prints
the run's data, checks, model and evaluation numbers (read only).

```bash
infra/aws/pipeline/sdk.sh upsert --scope americas-europe
infra/aws/pipeline/sdk.sh start --scope americas-europe
infra/aws/pipeline/sdk.sh status --scope americas-europe
```

This is still not the production build (that is `infra/aws/recluster/`, one VM over all 27.7 B cells,
`docs/ms5/recluster.md`): it is the same retraining workflow on a sample, with a registered model as the output.

## Runbook (Mac, Earthgrep admin login)

Run from the repo checkout. The SageMaker SDK v2 does not install on the workspace's Python 3.14, so pipeline.py runs
under Python 3.12 through uv.

```bash
cd "$HOME/Documents/Master/Class/AC 215 Advanced Practical Data Science/Project/WorksOnMyMachine"
aws login --profile earthgrep-mgmt          # on its own; it swallows the rest of a paste
```

1. AWS resources, once (own Pulumi project; owns nothing of the main `earthgrep` stack, so a plain `up` is safe):

   ```bash
   source infra/aws/common.sh && pulumi login "$PULUMI_BACKEND_URL"
   cd infra/aws/pipeline/stack
   pulumi stack init prod --secrets-provider "awskms://alias/earthgrep-pulumi?region=us-west-2"   # once
   pulumi up                                  # 20 resources (incl. the stack): bucket (+4 settings), 3 roles (+3 policies), registry group, secret, schedule, Lambda (+log group, URL, 2 permissions)
   cd -
   ```

2. W&B key, once (W&B / CoreWeave Forge: org settings -> API keys; runs land in that key's org):

   ```bash
   infra/aws/put-secret.sh pipeline/WANDB_API_KEY      # paste, input hidden
   ```

   Without a key the training still runs; it then logs to CloudWatch only.

3. SageMaker quota, once. New accounts have 0 for every instance type; this asks for 2 x `ml.m5.xlarge` for
   processing and for training jobs (Service Quotas, usually approved within minutes to a day):

   ```bash
   for kind in processing training; do
     code=$(aws service-quotas list-aws-default-service-quotas --service-code sagemaker --profile earthgrep-mgmt --region us-west-2 \
       --cli-connect-timeout 2 --query "Quotas[?QuotaName=='ml.m5.xlarge for $kind job usage'].QuotaCode" --output text)
     aws service-quotas request-service-quota-increase --service-code sagemaker --profile earthgrep-mgmt --region us-west-2 \
       --cli-connect-timeout 2 --quota-code "$code" --desired-value 2 --query 'RequestedQuota.[QuotaName,Status]' --output text
   done
   ```

4. Create or update the pipeline, start a run, watch it. `start` first checks the account's SageMaker quota for the
   instance type and stops with a list of usable types if it has none (then `start --instance <type>`):

   ```bash
   infra/aws/pipeline/sdk.sh upsert
   infra/aws/pipeline/sdk.sh start --wait          # about 20-30 min; prints the step table at the end
   infra/aws/pipeline/sdk.sh status                # the latest run's steps, any time
   infra/aws/pipeline/sdk.sh quotas                # instance types this account may use for SageMaker jobs
   ```

The pipeline graph and the registered model are in SageMaker Studio (Pipelines, Models -> Registered models), which
needs a Studio domain (console: SageMaker AI -> Domains -> Set up for single user). The same facts without Studio:
`infra/aws/pipeline/sdk.sh status`, and `aws sagemaker list-model-packages --model-package-group-name earthgrep-kmeans-nl-40m`.

## Serving the model (Lambda, MS3 item 2)

`serve/handler.py` runs as the Lambda function `eg-kmeans-serve` with a public Function URL, created by the same
Pulumi project (step 1 above). It serves the newest Approved model of the group; requests, configuration and costs
are in [`docs/ms3/README.md`](../../../docs/ms3/README.md) §2. After `pulumi up`:

```bash
URL=$(cd infra/aws/pipeline/stack && pulumi stack output serve_url)
curl -s "$URL"                     # model info; a new approved version is loaded on the next cold start
aws logs tail /aws/lambda/eg-kmeans-serve --profile earthgrep-mgmt --region us-west-2 --since 1h
```

## Develop

```bash
uv run pytest infra/aws/pipeline                     # unit tests of the steps on synthetic vectors
cd infra/aws/pipeline/steps && python fetch.py --max-tiles 2 --work /tmp/aef --out /tmp/aef/data   # real data
infra/aws/pipeline/sdk.sh definition                # the pipeline JSON, no AWS login (moto fakes S3)
```

The steps run in AWS's scikit-learn container (`1.4-2`), so they use only numpy plus `steps/requirements.txt` and
cannot import `earthgrep`; `steps/aefio.py` repeats the few lines of `earthgrep.aef` they need. `ruff.toml` here keeps
them Python 3.9-compatible.

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind. (CC-BY 4.0)
Netherlands outline: Natural Earth (public domain).
