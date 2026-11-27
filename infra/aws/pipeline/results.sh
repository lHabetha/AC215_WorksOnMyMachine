#!/usr/bin/env bash
# Read-only: the numbers of one pipeline run for the docs (Mac, after `aws login --profile earthgrep-mgmt`):
#   infra/aws/pipeline/results.sh [execution-id] [pipeline-name]
# Defaults: the newest run of earthgrep-kmeans-americas-europe-40m. Prints GetData's meta.json (without the tile
# list), ValidateData's checks, TrainKMeans' model.json (without centroids), Evaluate's evaluation.json and the
# registered model version.
set -euo pipefail
PIPE=${2:-earthgrep-kmeans-americas-europe-40m}
aws() { command aws --profile "${AWS_PROFILE:-earthgrep-mgmt}" --region us-west-2 --cli-connect-timeout 2 "$@"; }
arn=arn:aws:sagemaker:us-west-2:094028239533:pipeline/$PIPE
if [ -n "${1:-}" ]; then exe=$arn/execution/$1; else
  exe=$(aws sagemaker list-pipeline-executions --pipeline-name "$PIPE" --max-results 1 \
    --query 'PipelineExecutionSummaries[0].PipelineExecutionArn' --output text)
fi
echo "execution $exe"
steps=$(aws sagemaker list-pipeline-execution-steps --pipeline-execution-arn "$exe" --output json)
job() { python3 -c 'import json,sys; s=[x for x in json.load(sys.stdin)["PipelineExecutionSteps"] if x["StepName"]==sys.argv[1]][0]
m=s.get("Metadata",{}); print((m.get("ProcessingJob") or m.get("TrainingJob") or {}).get("Arn","").split("/")[-1])' "$1" <<<"$steps"; }
out() { aws sagemaker describe-processing-job --processing-job-name "$1" \
  --query "ProcessingOutputConfig.Outputs[?OutputName=='$2'].S3Output.S3Uri | [0]" --output text; }
short() { python3 -c 'import json,sys; d=json.load(sys.stdin)
for k in sys.argv[1:]: d.pop(k, None)
print(json.dumps(d, indent=1)[:4000])' "$@"; }
g=$(job GetData) v=$(job ValidateData) t=$(job TrainKMeans) e=$(job Evaluate)
echo "== GetData $g"; aws s3 cp --quiet "$(out "$g" data)/meta.json" - | short tiles
echo "== ValidateData $v"; aws s3 cp --quiet "$(out "$v" validation)/validation.json" - | short
echo "== TrainKMeans $t"
m=$(aws sagemaker describe-training-job --training-job-name "$t" --query 'ModelArtifacts.S3ModelArtifacts' --output text)
aws s3 cp --quiet "$m" - | python3 -c 'import sys,tarfile; t=tarfile.open(fileobj=sys.stdin.buffer, mode="r|gz")
for f in t:
    if f.name.endswith("model.json"): sys.stdout.write(t.extractfile(f).read().decode()); break' | short history
echo "== Evaluate $e"; aws s3 cp --quiet "$(out "$e" evaluation)/evaluation.json" - | short
echo "== registry"
aws sagemaker list-model-packages --model-package-group-name "$PIPE" --sort-by CreationTime --sort-order Descending \
  --max-results 1 --query 'ModelPackageSummaryList[0].[ModelPackageVersion,ModelApprovalStatus,CreationTime]' --output text
