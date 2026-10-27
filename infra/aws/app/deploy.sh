#!/usr/bin/env bash
# Deploy to the AWS App VMs from a laptop. Runs infra/aws/app/vm/deploy-stack.sh on EVERY App VM through SSM Run
# Command (no SSH, no open ports), so both VMs always serve the same commit.
#   infra/aws/app/deploy.sh dev [ref]   dev.earthgrep.com <- ref (default: origin/main), resolved once here
#   infra/aws/app/deploy.sh release     app.earthgrep.com <- exactly the commit dev runs (must match on all VMs),
#                                       tagged vYYYY.MM.DD[.n] (pushed to GitHub)
#   infra/aws/app/deploy.sh rollback <tag>   app.earthgrep.com <- an earlier release tag
#   infra/aws/app/deploy.sh status      what each stack runs on each VM
# Needs `aws login --profile earthgrep-mgmt` (or AWS_PROFILE). Never prints secrets.
set -euo pipefail
export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
# Only the Earthgrep Management Account; never Linus's personal account (cs2680-cli, 5085...).
[ "$ACCOUNT" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $ACCOUNT" >&2; exit 1; }
cd "$(dirname "$0")/../../.."

ids=$(aws ec2 describe-instances --filters Name=tag:Role,Values=earthgrep-app-vm Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].InstanceId' --output text)
[ -n "$ids" ] || { echo "no running App VM (tag Role=earthgrep-app-vm)" >&2; exit 1; }

run() {   # run <comment> <shell command>: on every App VM, wait, print each VM's output; fail if any failed
  local cmd_id status=0 id
  cmd_id=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids $ids --comment "$1" \
    --timeout-seconds 1800 --parameters "$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]], "executionTimeout": ["1800"]}))' "$2")" \
    --query Command.CommandId --output text)
  for id in $ids; do
    aws ssm wait command-executed --command-id "$cmd_id" --instance-id "$id" 2>/dev/null || status=1
    echo "== $id"
    aws ssm get-command-invocation --command-id "$cmd_id" --instance-id "$id" \
      --query '[Status, StandardOutputContent, StandardErrorContent]' --output text | tail -n 25
  done
  return $status
}

VM=/opt/earthgrep/bin/deploy-stack.sh
# The VM scripts themselves come from the commit being deployed to dev (a separate checkout, /opt/earthgrep/tools).
tools() { echo "git -C /opt/earthgrep/tools fetch -q --tags --force origin && git -C /opt/earthgrep/tools checkout -q --detach $1 && install -m 755 /opt/earthgrep/tools/infra/aws/app/vm/*.sh /opt/earthgrep/bin/"; }
case ${1:-} in
  dev)
    git fetch -q origin main --tags
    sha=$(git rev-parse --verify "${2:-origin/main}^{commit}")
    echo "dev <- $(git log -1 --format='%h %s' "$sha")"
    run "dev $sha" "$(tools "$sha") && $VM dev $sha"
    ;;
  release)
    devs=$(run "dev commit" "cat /opt/earthgrep/dev/DEPLOYED" | grep -Eo '[0-9a-f]{40}' | sort -u)
    [ "$(grep -c . <<<"$devs")" = 1 ] || { echo "dev differs between VMs or is empty: $devs" >&2; exit 1; }
    git fetch -q origin --tags --force
    # Release tag vYYYY.MM.DD[.n] (Boston date), reused if this commit already has one.
    tag=$(git tag --points-at "$devs" --list 'v20*' | sort -V | tail -n 1)
    if [ -z "$tag" ]; then
      tag=v$(TZ=America/New_York date +%Y.%m.%d) n=1
      while git rev-parse -q --verify "refs/tags/$tag" >/dev/null; do n=$((n + 1)); tag=v$(TZ=America/New_York date +%Y.%m.%d).$n; done
      git tag -a "$tag" -m "release $tag" "$devs"
      git push -q origin "refs/tags/$tag"
    fi
    echo "app <- $tag = $(git log -1 --format='%h %s' "$devs")"
    run "release $tag" "$VM app $tag"
    ;;
  rollback)
    tag=${2:?usage: deploy.sh rollback vYYYY.MM.DD[.n]}
    run "rollback $tag" "$VM app $tag"
    ;;
  status)
    run status 'for s in app dev; do printf "%s %s %s\n" $s "$(cat /opt/earthgrep/$s/DEPLOYED 2>/dev/null || echo placeholder)" \
      "$(curl -fsS --max-time 3 http://127.0.0.1:$([ $s = app ] && echo 9000 || echo 9001)/health || echo DOWN)"; done'
    ;;
  *) sed -n '2,9p' "$0"; exit 2 ;;
esac
