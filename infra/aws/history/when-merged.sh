#!/usr/bin/env bash
# Start a history job by itself once its go file lands on main, so nobody has to be awake for it. Runs ON the data box:
#   infra/aws/ops/run.sh infra/aws/history/when-merged.sh <name> [hours to wait, default 24]   (unit eg-job-when-merged)
#   infra/aws/ops/run.sh status when-merged
# Every 5 minutes it fetches main. When infra/aws/history/go/<name> exists there, it runs
#   history-vm.sh <job> --ref <that main commit> <the rest of go/<name>>
# once, from that commit, and exits with its result. The go file holds history-vm.sh's arguments on one line, e.g.
#   build --hours 20 --types "r7i.48xlarge" -- --tau 0.90
# Nothing runs unless a go file with this exact name is merged; after the wait it gives up.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
NAME=${1:?usage: when-merged.sh <name> [hours]}
HOURS=${2:-24}
case $NAME in *[!A-Za-z0-9._-]*) echo "bad name $NAME" >&2; exit 2 ;; esac
WORK=/opt/earthgrep/history
REPO_URL=git@github.com:lHabetha/AC215_WorksOnMyMachine.git
log() { echo "$(date -u +%FT%TZ) [when-merged] $*"; }

command -v git >/dev/null || dnf install -y -q git >/dev/null
if [ ! -f /root/.ssh/earthgrep_deploy ]; then   # as history-vm.sh
  install -d -m 700 /root/.ssh
  aws secretsmanager get-secret-value --secret-id earthgrep/shared/GITHUB_DEPLOY_KEY_B64 --query SecretString \
    --output text | base64 -d >/root/.ssh/earthgrep_deploy
  chmod 600 /root/.ssh/earthgrep_deploy
fi
grep -q earthgrep_deploy /root/.ssh/config 2>/dev/null ||
  printf 'Host github.com\n  IdentityFile /root/.ssh/earthgrep_deploy\n  IdentitiesOnly yes\n' >>/root/.ssh/config
grep -q '^github.com ssh-ed25519' /root/.ssh/known_hosts 2>/dev/null ||
  echo 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl' >>/root/.ssh/known_hosts
mkdir -p "$WORK"
[ -d "$WORK/repo/.git" ] || git clone -q "$REPO_URL" "$WORK/repo"
R=$WORK/repo

log "waiting up to $HOURS h for infra/aws/history/go/$NAME on main"
end=$((SECONDS + HOURS * 3600))
while [ $SECONDS -lt $end ]; do
  if git -C "$R" fetch -q origin main 2>/dev/null; then
    commit=$(git -C "$R" rev-parse FETCH_HEAD)
    if args=$(git -C "$R" show "$commit:infra/aws/history/go/$NAME" 2>/dev/null); then
      log "found go/$NAME at ${commit:0:7}: history-vm.sh $args"
      git -C "$R" show "$commit:infra/aws/history/history-vm.sh" >"$WORK/history-vm-$NAME.sh"
      eval "set -- $args"   # the go file holds words on purpose; eval keeps a quoted --types list together
      job=$1
      shift
      exec bash "$WORK/history-vm-$NAME.sh" "$job" --ref "$commit" "$@"
    fi
  else
    log "fetch failed; retrying"
  fi
  sleep 300
done
log "gave up: no go/$NAME on main after $HOURS h"
exit 1
