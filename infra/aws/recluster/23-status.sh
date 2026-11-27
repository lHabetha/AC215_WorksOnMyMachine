#!/usr/bin/env bash
# Recluster step 23-status (27 Nov 2026), read only, on the data box: run v3's progress (22-diag.sh) plus the state of
# the SageMaker side: the quota requests for the large instance types and the pipeline's newest executions. Calls the
# role may not make print their error and the step goes on.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=23-status bash "$(dirname "$0")/22-diag.sh" v3 2>&1 | grep -v '"assign progress"' | head -12
aws s3 cp --quiet "s3://earthgrep-data-094028239533-usw2/history/recluster/2025-v3/out/build-l40.out" - | tail -3 | cut -c1-200
echo "-- SageMaker quota requests"
aws service-quotas list-requested-service-quota-change-history --service-code sagemaker \
  --query 'RequestedQuotas[].[QuotaName,DesiredValue,Status,LastUpdated]' --output text 2>&1 | cut -c1-160 | head -6
echo "-- SageMaker pipelines"
for p in $(aws sagemaker list-pipelines --query 'PipelineSummaries[].PipelineName' --output text 2>&1 | head -c 300); do
  echo "$p: $(aws sagemaker list-pipeline-executions --pipeline-name "$p" --max-results 2 \
    --query 'PipelineExecutionSummaries[].[PipelineExecutionStatus,StartTime]' --output text 2>&1 | tr '\n' ' ' | cut -c1-160)"
done
