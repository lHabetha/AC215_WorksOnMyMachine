#!/usr/bin/env bash
# Recluster runner. Runs ON the data box as root, with its instance role, so the recluster needs no Mac and no login:
#   infra/aws/ops/run.sh infra/aws/recluster/runner.sh [days, default 7]     start once (unit eg-job-runner)
#   infra/aws/ops/run.sh status runner                                       what it found and started
# Every 5 minutes it fetches main. For each file infra/aws/recluster/go/<step> on main that it has not started yet,
# it starts infra/aws/recluster/<step>.sh from that main commit as its own systemd unit eg-rc-<step>, with the words
# of the go file as arguments. Each step starts once (marker in /opt/earthgrep/recluster/started/). Steps wait for
# each other themselves (S3 DONE markers), so the runner never blocks. Only merged code runs; after DAYS it exits.
# Each step's log goes to s3://<ops>/logs/data/jobs/rc-<step>-<time>.log when it ends, and every 2 minutes to
# s3://<data>/history/recluster/logs/<step>.log while it runs.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
DAYS=${1:-7}
WORK=/opt/earthgrep/recluster
REPO_URL=git@github.com:lHabetha/AC215_WorksOnMyMachine.git
OPS=s3://earthgrep-ops-094028239533-usw2/logs/data/jobs
LOGS=s3://earthgrep-data-094028239533-usw2/history/recluster/logs
log() { echo "$(date -u +%FT%TZ) [runner] $*"; }

command -v git >/dev/null || dnf install -y -q git >/dev/null
if [ ! -f /root/.ssh/earthgrep_deploy ]; then   # read-only deploy key, as history/when-merged.sh
  install -d -m 700 /root/.ssh
  aws secretsmanager get-secret-value --secret-id earthgrep/shared/GITHUB_DEPLOY_KEY_B64 --query SecretString \
    --output text | base64 -d >/root/.ssh/earthgrep_deploy
  chmod 600 /root/.ssh/earthgrep_deploy
fi
grep -q earthgrep_deploy /root/.ssh/config 2>/dev/null ||
  printf 'Host github.com\n  IdentityFile /root/.ssh/earthgrep_deploy\n  IdentitiesOnly yes\n' >>/root/.ssh/config
grep -q '^github.com ssh-ed25519' /root/.ssh/known_hosts 2>/dev/null ||
  echo 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl' >>/root/.ssh/known_hosts
mkdir -p "$WORK/started" "$WORK/steps"
[ -d "$WORK/repo/.git" ] || git clone -q "$REPO_URL" "$WORK/repo"
R=$WORK/repo

log "watching main for infra/aws/recluster/go/<step> for $DAYS days"
end=$((SECONDS + DAYS * 86400))
while [ $SECONDS -lt $end ]; do
  if git -C "$R" fetch -q origin main 2>/dev/null; then
    commit=$(git -C "$R" rev-parse FETCH_HEAD)
    for step in $(git -C "$R" ls-tree --name-only "$commit" infra/aws/recluster/go/ 2>/dev/null | xargs -rn1 basename | sort); do
      case $step in *[!A-Za-z0-9._-]*|README*) continue ;; esac
      [ -e "$WORK/started/$step" ] && continue
      dir=$WORK/steps/$step-${commit:0:7}
      rm -rf "$dir" && mkdir -p "$dir"
      if ! git -C "$R" archive "$commit" | tar -x -C "$dir"; then log "archive failed for $step"; continue; fi
      if [ ! -f "$dir/infra/aws/recluster/$step.sh" ]; then
        log "go/$step has no $step.sh at ${commit:0:7}; skipped"; touch "$WORK/started/$step"; continue
      fi
      args=$(head -1 "$dir/infra/aws/recluster/go/$step")
      echo "${commit} $args" >"$WORK/started/$step"
      log "start $step at ${commit:0:7}: $step.sh $args"
      systemctl reset-failed "eg-rc-$step" 2>/dev/null || true
      systemd-run --unit="eg-rc-$step" --collect -p Environment=AWS_REGION="$AWS_REGION" \
        -p Environment=RC_COMMIT="$commit" -p Environment=RC_SRC="$dir" -p WorkingDirectory="$dir" \
        /bin/bash -c "( while sleep 120; do journalctl -u eg-rc-$step -o cat --no-pager | aws s3 cp --quiet - $LOGS/$step.log; done ) & bg=\$!; \
          bash infra/aws/recluster/$step.sh $args; rc=\$?; kill \$bg 2>/dev/null; \
          journalctl -u eg-rc-$step -o cat --no-pager | tee >(aws s3 cp --quiet - $LOGS/$step.log) | \
          aws s3 cp --quiet - $OPS/rc-$step-\$(date -u +%Y%m%dT%H%M%SZ).log; exit \$rc" ||
        log "could not start $step"
    done
  else
    log "fetch failed; retrying"
  fi
  sleep 300
done
log "stopped after $DAYS days"
