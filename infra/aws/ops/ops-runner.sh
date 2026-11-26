#!/usr/bin/env bash
# Ops runner. Runs ON the data box as root, with its instance role, so a cloud thread can deploy without the Mac:
#   infra/aws/ops/run.sh infra/aws/ops/ops-runner.sh [days, default 30]   start once (unit eg-job-ops-runner)
#   infra/aws/ops/run.sh status ops-runner                                what it found and ran
# Every 2 minutes it fetches main. Each file infra/aws/ops/go/<step> on main that it has not run yet is one command
# (its first line), run ONCE, in name order, one at a time, from a checkout of that main commit. Only commands on the
# allowlist below run, with checked arguments; anything else is marked "refused". Everything else (release to app,
# Pulumi, IAM, deletes) stays with Linus.
# Status: s3://<ops>/status/ops/<step>.json (state, times, command, exit code, last 40 log lines, redacted), written at
# the start, every 30 s while it runs and at the end. dev.earthgrep.com/api/v1/ops/status shows it (ops token or admin).
# The full log of each step: s3://<ops>/logs/data/jobs/ops-<step>-<UTC time>.log. The scripts run with the box's role:
# a private AWS config gives the profile name they expect (earthgrep-mgmt) with no keys, so the CLI falls back to the
# instance role.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
DAYS=${1:-30}
WORK=${EG_OPS_WORK:-/opt/earthgrep/ops}
REPO_URL=${EG_REPO_URL:-git@github.com:lHabetha/AC215_WorksOnMyMachine.git}
OPS=${EG_OPS_BUCKET:-s3://earthgrep-ops-094028239533-usw2}
POLL_S=${EG_OPS_POLL_S:-120}
log() { echo "$(date -u +%FT%TZ) [ops-runner] $*"; }

if [ -z "${EG_REPO_URL:-}" ]; then   # on the box: git + the read-only deploy key (as recluster/runner.sh)
  command -v git >/dev/null || dnf install -y -q git >/dev/null
  if [ ! -f /root/.ssh/earthgrep_deploy ]; then
    install -d -m 700 /root/.ssh
    aws secretsmanager get-secret-value --secret-id earthgrep/shared/GITHUB_DEPLOY_KEY_B64 --query SecretString \
      --output text | base64 -d >/root/.ssh/earthgrep_deploy
    chmod 600 /root/.ssh/earthgrep_deploy
  fi
  grep -q earthgrep_deploy /root/.ssh/config 2>/dev/null ||
    printf 'Host github.com\n  IdentityFile /root/.ssh/earthgrep_deploy\n  IdentitiesOnly yes\n' >>/root/.ssh/config
  grep -q '^github.com ssh-ed25519' /root/.ssh/known_hosts 2>/dev/null ||
    echo 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl' >>/root/.ssh/known_hosts
fi
mkdir -p "$WORK/done" "$WORK/logs"
[ -d "$WORK/repo/.git" ] || git clone -q "$REPO_URL" "$WORK/repo"
R=$WORK/repo
if [ -z "${EG_OPS_AWS_CONFIG_KEEP:-}" ]; then
  printf '[profile earthgrep-mgmt]\nregion = %s\n' "$AWS_REGION" >"$WORK/aws-config"
  export AWS_CONFIG_FILE=$WORK/aws-config AWS_SHARED_CREDENTIALS_FILE=/dev/null
fi

# allowed <words...>: exit 0 if the command is on the allowlist (deploy.sh subcommands, confirm-email.sh)
allowed() {
  local n='^[1-8]$'
  case "$*" in
    "deploy dev" | "deploy status" | "deploy refresh" | "deploy keycheck" | "deploy k8s-install" | "deploy k8s-status" | \
      "deploy to-k8s dev" | "deploy to-compose dev" | "search-health") return 0 ;;
  esac
  [ "$1 ${2:-}" = "deploy dev" ] && [ $# = 3 ] && [[ $3 =~ ^[0-9a-f]{40}$ ]] && return 0
  [ "$1 ${2:-} ${3:-}" = "deploy k8s-scale api" ] && [ $# = 4 ] && [[ $4 =~ $n ]] && return 0
  [ "$1 ${2:-} ${3:-}" = "deploy k8s-scale agents" ] && [ $# = 4 ] && [[ $4 =~ $n || $4 = auto ]] && return 0
  [ "$1" = confirm-email ] && [ $# = 3 ] && [[ $2 =~ ^(dev|app)$ && $3 =~ ^[a-z0-9._+-]+-probe@earthgrep\.local$ ]] && return 0
  return 1
}
script_for() { case $1 in deploy) echo infra/aws/app/deploy.sh ;; confirm-email) echo infra/aws/app/confirm-email.sh ;;
  search-health) echo infra/aws/app/search-health.sh ;; esac; }

# status <step> <state> <commit> <command> <rc> <started> [log file]: the step's JSON, redacted, to S3
status() {
  python3 - "$@" <<'PY' | aws s3 cp --quiet --content-type application/json - "$OPS/status/ops/$1.json" || log "status upload failed"
import json, re, sys, time
step, state, commit, command, rc, started = sys.argv[1:7]
lines = []
if len(sys.argv) > 7:
    try:
        lines = open(sys.argv[7], errors="replace").read().splitlines()[-40:]
    except OSError:
        pass
RULES = [
    (re.compile(r"sk-ant-[A-Za-z0-9_-]+"), "sk-ant-***"),
    (re.compile(r"\beg_[A-Za-z0-9_-]{12,}"), "eg_***"),
    (re.compile(r"\b(A[KS]IA[0-9A-Z]{16})\b"), "AWS-KEY-***"),
    (re.compile(r"([a-z][a-z0-9+.-]*://)[^/\s:@]*:[^@\s]+@"), r"\1***@"),
    (re.compile(r"(?i)\bbearer\s+\S+"), "Bearer ***"),
    (re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|cookie)[A-Za-z0-9_]*(\s*[=:]\s*|\s+)(?!\*\*\*)\S+"), r"\1\2***"),
    (re.compile(r"[A-Za-z0-9+/=_-]{48,}"), "***"),
]
def redact(s: str) -> str:
    for rx, rep in RULES:
        s = rx.sub(rep, s)
    return s[:300]
print(json.dumps({
    "runner": "ops", "step": step, "state": state, "commit": commit[:12], "command": command,
    "rc": int(rc) if rc.lstrip("-").isdigit() else None, "started": started or None,
    "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tail": [redact(l) for l in lines],
}))
PY
}

run_step() {   # run_step <step> <commit>
  local step=$1 commit=$2 words cmd script out rc=0 started bg
  started=$(date -u +%FT%TZ)
  words=$(git -C "$R" show "$commit:infra/aws/ops/go/$step" | head -n 1 | tr -s ' \t' '  ' | sed 's/^ //; s/ $//')
  echo "$commit $words" >"$WORK/done/$step"
  # shellcheck disable=SC2086 # word splitting is the point: the allowlist checks each word
  if ! allowed $words; then
    log "refused $step: '$words' is not on the allowlist"
    status "$step" refused "$commit" "$words" -1 "$started"
    return 0
  fi
  read -r cmd _ <<<"$words"
  script=$(script_for "$cmd")
  out=$WORK/logs/$step.log
  git -C "$R" checkout -q --detach "$commit"
  log "run $step at ${commit:0:7}: $script ${words#"$cmd" }"
  status "$step" running "$commit" "$words" -1 "$started"
  ( while sleep 30; do status "$step" running "$commit" "$words" -1 "$started" "$out"; done ) &
  bg=$!
  # shellcheck disable=SC2086
  (cd "$R" && timeout 3h bash "$script" ${words#"$cmd" }) >"$out" 2>&1 || rc=$?
  kill "$bg" 2>/dev/null || true
  wait "$bg" 2>/dev/null || true
  status "$step" "$([ "$rc" = 0 ] && echo "done" || echo failed)" "$commit" "$words" "$rc" "$started" "$out"
  aws s3 cp --quiet "$out" "$OPS/logs/data/jobs/ops-$step-$(date -u +%Y%m%dT%H%M%SZ).log" || true
  log "$step finished: exit $rc"
}

log "watching main for infra/aws/ops/go/<step> for $DAYS days"
end=$((SECONDS + DAYS * 86400))
while [ $SECONDS -lt $end ]; do
  if git -C "$R" fetch -q origin main 2>/dev/null; then
    commit=$(git -C "$R" rev-parse FETCH_HEAD)
    for step in $(git -C "$R" ls-tree --name-only "$commit" infra/aws/ops/go/ 2>/dev/null | xargs -rn1 basename | sort); do
      case $step in *[!A-Za-z0-9._-]* | README*) continue ;; esac
      [ -e "$WORK/done/$step" ] && continue
      run_step "$step" "$commit"
    done
  else
    log "fetch failed; retrying"
  fi
  [ -z "${EG_OPS_ONCE:-}" ] || break
  sleep "$POLL_S"
done
log "stopped"
