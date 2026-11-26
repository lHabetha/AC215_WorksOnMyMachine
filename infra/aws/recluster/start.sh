#!/usr/bin/env bash
# One paste on the Mac (Earthgrep admin login), then the recluster runs without the Mac:
#   1. starts the recluster runner on the data box (runner.sh next to this file; it starts each merged step itself)
#   2. asks AWS for SageMaker quota for one big training and one big processing instance (the MS5 pipeline run)
#   3. measures the search box NVMe (df + biggest folders), for the disk estimate
# It changes nothing on the search box, deletes nothing, and creates no S3 data.
set -uo pipefail
export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
aws() { command aws --cli-connect-timeout 2 "$@"; }   # IPv6 to AWS is black-holed on the Mac network
HERE=$(cd "$(dirname "$0")" && pwd)
REPO="$HOME/Documents/Master/Class/AC 215 Advanced Practical Data Science/Project/WorksOnMyMachine"
acct=$(aws sts get-caller-identity --query Account --output text) || { echo "not logged in: run aws login --profile earthgrep-mgmt first"; exit 1; }
[ "$acct" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $acct"; exit 1; }

echo "== 1. runner on the data box"
cd "$REPO" || exit 1
bash infra/aws/ops/run.sh "$HERE/runner.sh" 7 || echo "RUNNER START FAILED"
sleep 20
bash infra/aws/ops/run.sh status runner | tail -8

echo "== 2. SageMaker quota requests (1 x ml.m5.24xlarge for training and for processing)"
for kind in training processing; do
  name="ml.m5.24xlarge for $kind job usage"
  code=$(aws service-quotas list-aws-default-service-quotas --service-code sagemaker \
    --query "Quotas[?QuotaName=='$name'].QuotaCode" --output text)
  cur=$(aws service-quotas get-service-quota --service-code sagemaker --quota-code "$code" --query Quota.Value --output text 2>/dev/null || echo 0)
  echo "$name: now $cur"
  if [ "${cur%.*}" -lt 1 ] 2>/dev/null; then
    aws service-quotas request-service-quota-increase --service-code sagemaker --quota-code "$code" --desired-value 1 \
      --query 'RequestedQuota.[QuotaName,Status]' --output text || echo "  request failed (maybe one is already open)"
  fi
done

echo "== 3. search box disk (read only)"
sid=$(aws ec2 describe-instances --filters Name=tag:Name,Values=eg-search Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].InstanceId' --output text)
if [ -n "$sid" ]; then
  cmd='df -h | grep -v tmpfs; echo; du -xh --max-depth=2 /mnt/index /mnt/*  2>/dev/null | sort -h | tail -45; echo; ls /mnt/index; ls /mnt/index/* | head -80'
  c=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids "$sid" \
    --parameters "$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]], "executionTimeout": ["900"]}))' "$cmd")" \
    --query Command.CommandId --output text)
  for _ in $(seq 60); do   # du over the store can take minutes
    st=$(aws ssm get-command-invocation --command-id "$c" --instance-id "$sid" --query Status --output text 2>/dev/null)
    case $st in Success|Failed|TimedOut|Cancelled) break ;; esac
    sleep 15
  done
  aws ssm get-command-invocation --command-id "$c" --instance-id "$sid" --query StandardOutputContent --output text
else
  echo "search box not running?"
fi
echo "== done. You can close the Mac; the runner keeps going on the data box."
