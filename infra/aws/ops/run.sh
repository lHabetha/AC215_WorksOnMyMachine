#!/usr/bin/env bash
# Run a long job on the data box, detached, with the box's instance role (never expires, unlike the Mac's
# `aws login` session, and does not need the Mac awake). Rule: any job longer than a few minutes runs this way.
#   infra/aws/ops/run.sh <script> [args...]   start: sends the script over SSM, runs it as systemd unit eg-job-<name>
#   infra/aws/ops/run.sh status <name>        state + last 30 log lines (journalctl -u eg-job-<name>)
#   infra/aws/ops/run.sh stop <name>          stop the job (systemctl stop eg-job-<name>); its files stay
#   EG_BOX=eg-search infra/aws/ops/run.sh ... the same on the search box (its role, its logs/search/ prefix)
# Logs also land in s3://earthgrep-ops-094028239533-usw2/logs/<box>/jobs/<name>-<UTC time>.log when the job ends
# (<box> = data or search).
set -euo pipefail
export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
[ "$(aws sts get-caller-identity --query Account --output text)" = 094028239533 ] || { echo "refusing: wrong account" >&2; exit 1; }
box=${EG_BOX:-eg-data}
case $box in eg-data | eg-search) ;; *) echo "EG_BOX must be eg-data or eg-search" >&2; exit 1 ;; esac
logs=logs/${box#eg-}/jobs
id=$(aws ec2 describe-instances --filters Name=tag:Name,Values="$box" Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].InstanceId' --output text)
[ -n "$id" ] || { echo "$box is not running" >&2; exit 1; }

ssm() {   # ssm <shell command>: run on the box, print its output
  local c
  c=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids "$id" \
    --parameters "$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]]}))' "$1")" \
    --query Command.CommandId --output text)
  aws ssm wait command-executed --command-id "$c" --instance-id "$id" 2>/dev/null || true
  aws ssm get-command-invocation --command-id "$c" --instance-id "$id" \
    --query '[Status, StandardOutputContent, StandardErrorContent]' --output text
}

if [ "${1:-}" = status ]; then
  ssm "systemctl show -p ActiveState -p Result eg-job-${2:?name}; journalctl -u eg-job-$2 --no-pager -n 30 -o cat"
  exit
fi
if [ "${1:-}" = stop ]; then
  [[ ${2:?name} =~ ^[a-z0-9-]+$ ]] || { echo "bad job name" >&2; exit 1; }
  ssm "systemctl stop eg-job-$2 2>/dev/null || true; systemctl reset-failed eg-job-$2 2>/dev/null || true
systemctl show -p ActiveState eg-job-$2"
  exit
fi
script=${1:?usage: run.sh <script> [args...] | status <name>}
shift
name=$(basename "$script" .sh)
b64=$(base64 <"$script" | tr -d '\n')
args=$(printf ' %q' "$@")
ssm "set -e; mkdir -p /opt/earthgrep/jobs; echo $b64 | base64 -d >/opt/earthgrep/jobs/$name.sh; chmod 700 /opt/earthgrep/jobs/$name.sh
systemctl reset-failed eg-job-$name 2>/dev/null || true
systemd-run --unit=eg-job-$name --collect -p Environment=AWS_REGION=$AWS_REGION /bin/bash -c '/opt/earthgrep/jobs/$name.sh$args; rc=\$?; journalctl -u eg-job-$name -o cat --no-pager | aws s3 cp --quiet - s3://earthgrep-ops-094028239533-usw2/$logs/$name-\$(date -u +%Y%m%dT%H%M%SZ).log; exit \$rc'
echo started eg-job-$name"
