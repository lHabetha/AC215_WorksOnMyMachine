#!/usr/bin/env bash
# Instance state, uptime and the tail of the run log (the VM syncs results/ to S3 every few minutes).
source "$(dirname "$0")/common.sh"
ID="$(instance_id)"
if [[ -n "$ID" ]]; then
  aws ec2 describe-instances --instance-ids $ID \
    --query 'Reservations[].Instances[].[InstanceId,State.Name,InstanceType,LaunchTime,Tags[?Key==`Run`]|[0].Value]' --output text
else
  echo "no live instance"
fi
RUN="${1:-$(aws s3 ls "s3://$BUCKET/aws-320m/" | awk '{print $2}' | sort | tail -1 | tr -d /)}"
echo "run $RUN:"
aws s3 cp --only-show-errors "s3://$BUCKET/aws-320m/$RUN/results/run.log" - 2>/dev/null | tail -${LINES_TAIL:-25} || echo "(no log yet)"
