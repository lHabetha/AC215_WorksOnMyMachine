#!/usr/bin/env bash
# Deploy to your agent lab from a laptop (runbook: infra/aws/lab/README.md). Runs infra/aws/lab/vm/deploy-lab.sh on
# your lab VM through SSM Run Command (no SSH, no open port) and prints its output.
#   infra/aws/lab/deploy.sh <branch|tag|sha>   <name>.earthgrep.com <- that ref (push the branch to GitHub first)
#   infra/aws/lab/deploy.sh status             what runs, /health, containers
#   infra/aws/lab/deploy.sh logs [service]     last 200 log lines of agents (or api, postgres, redis)
# Lab name: $EG_LAB (default luka). Needs `aws login --profile earthgrep` (or AWS_PROFILE). Never prints secrets.
set -euo pipefail
export AWS_PROFILE=${AWS_PROFILE:-earthgrep} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
LAB=${EG_LAB:-luka}
# IPv6 to AWS is black-holed on some networks: without a short connect timeout the CLI waits minutes per call.
aws() { command aws --cli-connect-timeout 2 "$@"; }
ACCOUNT=$(aws sts get-caller-identity --query Account --output text) || { echo "run: aws login --profile $AWS_PROFILE" >&2; exit 1; }
[ "$ACCOUNT" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $ACCOUNT" >&2; exit 1; }

id=$(aws ec2 describe-instances --filters "Name=tag:Name,Values=eg-lab-$LAB" Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].InstanceId' --output text)
[ -n "$id" ] || { echo "eg-lab-$LAB is not running (start it: aws ec2 start-instances --instance-ids <id>)" >&2; exit 1; }

case ${1:-} in
  status) cmd="/opt/earthgrep/bin/deploy-lab.sh status" ;;
  logs)
    svc=${2:-agents}
    [[ $svc =~ ^[a-z-]+$ ]] || { echo "bad service name" >&2; exit 2; }
    cmd="cd /opt/earthgrep/lab/repo && docker compose logs --no-color --tail 200 $svc"
    ;;
  '' | -*) sed -n '2,8p' "$0"; exit 2 ;;
  *)
    [[ $1 =~ ^[A-Za-z0-9._/-]+$ ]] || { echo "bad ref: $1" >&2; exit 2; }
    echo "eg-lab-$LAB <- $1 (build + restart, ~2-5 min)"
    cmd="/opt/earthgrep/bin/deploy-lab.sh $1"
    ;;
esac

# The command goes in through a temp file, never through a pipe (the macOS CLI reads file:///dev/stdin as empty).
tmp=$(mktemp -d) && trap 'rm -rf "$tmp"' EXIT
python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]], "executionTimeout": ["1800"]}))' "$cmd" >"$tmp/p.json"
cmd_id=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids "$id" --comment "lab $LAB: ${1}" \
  --timeout-seconds 1800 --parameters "file://$tmp/p.json" --query Command.CommandId --output text)
status=0
aws ssm wait command-executed --command-id "$cmd_id" --instance-id "$id" 2>/dev/null || status=1
aws ssm get-command-invocation --command-id "$cmd_id" --instance-id "$id" \
  --query '[StandardOutputContent, StandardErrorContent]' --output text | tail -n 60
[ $status = 0 ] || echo "FAILED (full log on the VM: sudo journalctl or /var/log/earthgrep; or deploy.sh logs)" >&2
exit $status
