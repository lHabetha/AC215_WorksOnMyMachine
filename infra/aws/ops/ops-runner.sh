#!/usr/bin/env bash
# Ops runner. Runs ON the data box as root, with its instance role, so a cloud thread can deploy without the Mac:
#   infra/aws/ops/run.sh infra/aws/ops/ops-runner.sh [days, default 30]   start once (unit eg-job-ops-runner)
#   infra/aws/ops/run.sh status ops-runner                                what it found and ran
# Every 2 minutes it fetches main. Each file infra/aws/ops/go/<step> on main that it has not run yet is one command
# (its first line), run ONCE, in name order, one at a time, from a checkout of that main commit. Only commands on the
# allowlist below run, with checked arguments; anything else is marked "refused". Everything else (release to app,
# Pulumi, IAM, deletes) stays with Linus.
# Auto-deploy (Linus, 28 Nov 2026: he and Nic build on dev by merging to main): after the go-steps,
# when main has changed files that the dev stack is built from (DEV_PATHS) since the last dev deploy, it runs
# `deploy.sh dev <that main commit>` as step auto-dev-<UTC time>-<sha>. Many merges during one deploy give one deploy
# of the newest main. Pause with a go-step `auto-dev off`, resume with `auto-dev on`.
# Self-update: when ops-runner.sh on main differs from the running copy (and passes `bash -n`), the runner replaces
# itself between steps and keeps its end date, so a change to this file needs no restart from the Mac.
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
# What the dev stack is built from (infra/aws/app/vm/deploy-stack.sh, infra/compose, infra/k8s): a merge that touches
# none of these (docs, recluster, search box scripts) does not redeploy dev.
DEV_PATHS=(src infra/compose infra/k8s infra/aws/app pyproject.toml uv.lock)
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

# allowed <words...>: exit 0 if the command is on the allowlist (deploy.sh subcommands, confirm-email.sh, chat-report.sh)
allowed() {
  local n='^[1-8]$'
  case "$*" in
    "deploy dev" | "deploy status" | "deploy refresh" | "deploy keycheck" | "deploy k8s-install" | "deploy k8s-status" | \
      "deploy to-k8s dev" | "deploy to-compose dev" | "search-health" | "auto-dev off" | "auto-dev on") return 0 ;;
  esac
  [ "$1 ${2:-}" = "deploy dev" ] && [ $# = 3 ] && [[ $3 =~ ^[0-9a-f]{40}$ ]] && return 0
  [ "$1 ${2:-} ${3:-}" = "deploy k8s-scale api" ] && [ $# = 4 ] && [[ $4 =~ $n ]] && return 0
  [ "$1 ${2:-} ${3:-}" = "deploy k8s-scale agents" ] && [ $# = 4 ] && [[ $4 =~ $n || $4 = auto ]] && return 0
  [ "$1" = confirm-email ] && [ $# = 3 ] && [[ $2 =~ ^(dev|app)$ && $3 =~ ^[a-z0-9._+-]+-probe@earthgrep\.local$ ]] && return 0
  # energy-load <YYYY-MM>: build and load the US energy tables (infra/aws/osm/energy-load.sh; new tables only)
  [ "$1" = energy-load ] && [ $# = 2 ] && [[ $2 =~ ^20[0-9]{2}-(0[1-9]|1[0-2])$ ]] && return 0
  # chat-report <dev|app> timings <1-4 words> | new <days> [page]: read-only chat report (infra/aws/ops/chat-report.sh)
  if [ "$1" = chat-report ] && [[ ${2:-} =~ ^(dev|app)$ ]]; then
    if [ "${3:-}" = timings ] && [ $# -ge 4 ] && [ $# -le 7 ]; then
      local w
      for w in "${@:4}"; do [[ $w =~ ^[A-Za-z0-9]{2,30}$ ]] || return 1; done
      return 0
    fi
    [ "${3:-}" = new ] && [ $# -ge 4 ] && [ $# -le 5 ] && [[ $4 =~ ^[0-9]{1,2}$ && ${5:-1} =~ ^[1-9]$ ]] && return 0
  fi
  return 1
}
script_for() { case $1 in deploy) echo infra/aws/app/deploy.sh ;; confirm-email) echo infra/aws/app/confirm-email.sh ;;
  search-health) echo infra/aws/app/search-health.sh ;; chat-report) echo infra/aws/ops/chat-report.sh ;;
  energy-load) echo infra/aws/osm/energy-load.sh ;; esac; }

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

run_step() {   # run_step <step> <commit>: the first line of go/<step> at <commit>
  local words
  words=$(git -C "$R" show "$2:infra/aws/ops/go/$1" | head -n 1 | tr -s ' \t' '  ' | sed 's/^ //; s/ $//')
  echo "$2 $words" >"$WORK/done/$1"
  run_words "$1" "$2" "$words"
}

run_words() {   # run_words <step> <commit> <command words>: check the allowlist, run, write status
  local step=$1 commit=$2 words=$3 cmd script out rc=0 started bg
  started=$(date -u +%FT%TZ)
  # shellcheck disable=SC2086 # word splitting is the point: the allowlist checks each word
  if ! allowed $words; then
    log "refused $step: '$words' is not on the allowlist"
    status "$step" refused "$commit" "$words" -1 "$started"
    return 0
  fi
  read -r cmd _ <<<"$words"
  if [ "$cmd" = auto-dev ]; then   # the pause switch: no script, only a file
    if [ "$words" = "auto-dev off" ]; then touch "$WORK/auto-dev-off"; else rm -f "$WORK/auto-dev-off"; fi
    log "$step: $words"
    status "$step" "done" "$commit" "$words" 0 "$started"
    return 0
  fi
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
  # A go-step that deployed dev counts as the last dev deploy, so auto-dev does not deploy the same code again.
  case $words in "deploy dev") echo "$commit" >"$WORK/auto-dev-last" ;; "deploy dev "*) echo "${words##* }" >"$WORK/auto-dev-last" ;; esac
}

auto_dev() {   # auto_dev <main commit>: deploy dev when the files dev is built from changed since the last dev deploy
  local commit=$1 last=""
  [ -e "$WORK/auto-dev-off" ] && return 0
  last=$(cat "$WORK/auto-dev-last" 2>/dev/null || true)
  [ "$last" = "$commit" ] && return 0
  if [ -n "$last" ] && git -C "$R" cat-file -e "$last^{commit}" 2>/dev/null &&
    git -C "$R" diff --quiet "$last" "$commit" -- "${DEV_PATHS[@]}"; then
    echo "$commit" >"$WORK/auto-dev-last"   # nothing dev runs changed (docs, recluster, ...): no deploy
    return 0
  fi
  # Written before the deploy: a failed deploy is not retried in a loop; the next merge to main tries again.
  echo "$commit" >"$WORK/auto-dev-last"
  run_words "auto-dev-$(date -u +%Y%m%dT%H%M%SZ)-${commit:0:7}" "$commit" "deploy dev $commit"
}

self_update() {   # self_update <main commit>: run the newest ops-runner.sh from main, same end date
  local new=$0.new
  git -C "$R" show "$1:infra/aws/ops/ops-runner.sh" >"$new" 2>/dev/null || { rm -f "$new"; return 0; }
  if cmp -s "$new" "$0"; then rm -f "$new"; return 0; fi
  if ! bash -n "$new" 2>/dev/null; then
    log "ops-runner.sh on main ${1:0:7} has a syntax error: keeping the running copy"
    rm -f "$new"
    return 0
  fi
  chmod 700 "$new"
  mv "$new" "$0"
  log "ops-runner.sh changed on main (${1:0:7}): restarting with the new copy"
  exec bash "$0" "$DAYS"
}

# EG_OPS_END: the end time (epoch s), kept across self-updates. EG_OPS_SELF_UPDATE=0 turns self-update off (tests).
export EG_OPS_END=${EG_OPS_END:-$(($(date +%s) + DAYS * 86400))}
log "watching main for infra/aws/ops/go/<step> until $(date -u -d "@$EG_OPS_END" +%FT%TZ 2>/dev/null || echo "$EG_OPS_END")"
while [ "$(date +%s)" -lt "$EG_OPS_END" ]; do
  if git -C "$R" fetch -q origin main 2>/dev/null; then
    commit=$(git -C "$R" rev-parse FETCH_HEAD)
    for step in $(git -C "$R" ls-tree --name-only "$commit" infra/aws/ops/go/ 2>/dev/null | xargs -rn1 basename | sort); do
      case $step in *[!A-Za-z0-9._-]* | README*) continue ;; esac
      [ -e "$WORK/done/$step" ] && continue
      run_step "$step" "$commit"
    done
    auto_dev "$commit"
    [ "${EG_OPS_SELF_UPDATE:-1}" = 0 ] || self_update "$commit"
  else
    log "fetch failed; retrying"
  fi
  [ -z "${EG_OPS_ONCE:-}" ] || break
  sleep "$POLL_S"
done
log "stopped"
