#!/usr/bin/env bash
# Deploy the search service to the AWS search box from a laptop, through SSM Run Command (no SSH, no open ports).
#   infra/aws/search/deploy.sh [ref]   check out ref (default: origin/main, resolved here) on the box, build, up
#   infra/aws/search/deploy.sh status  deployed commit, containers, /health through the gate, index state
#   infra/aws/search/deploy.sh history install/start history-sync.service: the change store S3 -> /mnt/index/history
#   infra/aws/search/deploy.sh prune [--dry-run]  remove the index builds on the NVMe that search no longer serves
#                                      (vm/prune-builds.sh; they stay in S3)
#   infra/aws/search/deploy.sh switch  deploy origin/main, then switch to the builds in sources.env (vm/switch.sh, runs
#                                      on the box for hours as unit eg-switch; `status` shows its log). A switch
#                                      that is still running is stopped and started again: every step resumes.
# The on-box script (vm/deploy-search.sh) is sent with the command, so the box needs nothing pre-installed.
# Needs `aws login --profile earthgrep-mgmt` (or AWS_PROFILE). Never prints secrets.
set -euo pipefail
export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
# Only the Earthgrep Management Account; never Linus's personal account (cs2680-cli, 5085...).
[ "$ACCOUNT" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $ACCOUNT" >&2; exit 1; }
cd "$(dirname "$0")"

# EG_SEARCH_ID=i-... picks one box while two run (a box swap: the new one is deployed and tested before the old goes)
id=${EG_SEARCH_ID:-$(aws ec2 describe-instances --filters Name=tag:Name,Values=eg-search \
  Name=instance-state-name,Values=running --query 'Reservations[].Instances[].InstanceId' --output text)}
[ -n "$id" ] || { echo "the search box (tag Name=eg-search) is not running" >&2; exit 1; }
[[ "$id" =~ ^i-[0-9a-f]+$ ]] || { echo "several search boxes run ($id): set EG_SEARCH_ID" >&2; exit 1; }

run() {   # run <comment> <shell command>: on the box, wait, print the output; fail if the command failed
  local cmd_id status=0
  cmd_id=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids "$id" --comment "$1" \
    --timeout-seconds 3600 --parameters "$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]], "executionTimeout": ["3600"]}))' "$2")" \
    --query Command.CommandId --output text)
  aws ssm wait command-executed --command-id "$cmd_id" --instance-id "$id" 2>/dev/null || status=1
  aws ssm get-command-invocation --command-id "$cmd_id" --instance-id "$id" \
    --query '[Status, StandardOutputContent, StandardErrorContent]' --output text | tail -n 40
  return $status
}

case ${1:-origin/main} in
  status)
    run "search status" 'cat /opt/earthgrep/search/DEPLOYED; docker ps --format "{{.Names}} {{.Status}}";
      ls /mnt/index; cat /mnt/index/READY 2>/dev/null || echo "index: not ready";
      echo "history: $(readlink /mnt/index/history/current 2>/dev/null || echo none) ($(systemctl is-active history-sync 2>/dev/null))";
      journalctl -u history-sync --no-pager -n 3 -o cat 2>/dev/null; df -h /mnt/index | tail -1;
      [ -f /var/log/eg-switch.log ] && { echo "switch ($(systemctl is-active eg-switch 2>/dev/null)):"; tail -n 8 /var/log/eg-switch.log; };
      set -a; . /opt/earthgrep/search/repo/.env; curl -fsS -H "X-Internal-Token: $SEARCH_INTERNAL_TOKEN" "http://$SEARCH_IP:9200/health"'
    ;;
  history)
    script=$(base64 <vm/history-sync.sh | tr -d '\n')
    run "history sync" "echo $script | base64 -d >/opt/earthgrep/bin/history-sync.sh && chmod 755 /opt/earthgrep/bin/history-sync.sh && /opt/earthgrep/bin/history-sync.sh"
    ;;
  prune)
    script=$(base64 <vm/prune-builds.sh | tr -d '\n')
    run "search prune" "echo $script | base64 -d >/opt/earthgrep/bin/prune-builds.sh && chmod 755 /opt/earthgrep/bin/prune-builds.sh && /opt/earthgrep/bin/prune-builds.sh /mnt/index ${2:-}"
    ;;
  switch)
    ./deploy.sh origin/main   # (cwd is infra/aws/search)
    script=$(base64 <vm/switch.sh | tr -d '\n')
    run "search switch" "echo $script | base64 -d >/opt/earthgrep/bin/switch.sh && chmod 755 /opt/earthgrep/bin/switch.sh &&
      if systemctl is-active -q eg-switch; then systemctl stop eg-switch; echo 'stopped the running switch'; fi &&
      systemd-run --unit=eg-switch --collect /opt/earthgrep/bin/switch.sh && echo 'switch started (unit eg-switch)'"
    ;;
  *)
    git fetch -q origin main
    sha=$(git rev-parse --verify "${1:-origin/main}^{commit}")
    echo "search <- $(git log -1 --format='%h %s' "$sha")"
    script=$(base64 <vm/deploy-search.sh | tr -d '\n')
    run "search $sha" "mkdir -p /opt/earthgrep/bin && echo $script | base64 -d >/opt/earthgrep/bin/deploy-search.sh && chmod 755 /opt/earthgrep/bin/deploy-search.sh && /opt/earthgrep/bin/deploy-search.sh $sha"
    ;;
esac
