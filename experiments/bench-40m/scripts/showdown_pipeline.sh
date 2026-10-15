#!/usr/bin/env bash
# The showdown, unattended, on a freshly started earthgrep-bench-c4d: no agent step, everything backed up, and the
# VM shuts itself down (termination action Stop: TERMINATED, not deleted).
#   tmux new-session -d -s showdown "nohup bash ~/repo/experiments/bench-40m/scripts/showdown_pipeline.sh > ~/showdown.log 2>&1"
# (not through scripts/bg.sh: the pipeline shuts the VM down itself, so a bg exit-code file would never be written)
# - `sudo shutdown -h +200` first: a dead-man switch, whatever happens below.
# - Steps in order, each under its own timeout and through scripts/run_and_backup.sh (its run directories reach the
#   bucket before the next step starts). A failed step is logged and the chain goes on.
# - STATUS.md (step, start, end, ok/failed, key line) after every step, copied to the bucket every time.
# - At the end: report, STATUS.md, logs and the tag's pointer files to $BUCKET/$PREFIX/showdown-$TAG/, then shutdown.
# REPO, DATA, BUCKET, PREFIX and DEADMAN_MIN can be set in the environment (tests/test_scripts.py runs it with shims).
set -uo pipefail

REPO=${REPO:-$HOME/repo}
DATA=${DATA:-/mnt/data}
BUCKET=${BUCKET:-gs://earthgrep-dev-layers}
PREFIX=${PREFIX:-runs-c4d-highmem-64-lssd}
DEADMAN_MIN=${DEADMAN_MIN:-200}
OSMREF=${OSMREF:-osm/showdown-20261015}
TRAIN=20261015T012348Z-1c12cb23
SIM=20261015T060918Z-25fcf599
SEEDS=seeds/seeds-v3-demo.json
TAG=$(date -u +%Y%m%dT%H%M%SZ)
B=$REPO/experiments/bench-40m
OUT=$DATA/showdown-$TAG
STATUS=$OUT/STATUS.md
export BENCH_DATA_DIR=$DATA BENCH_BUCKET=$BUCKET BENCH_RUNS_PREFIX=$PREFIX EARTHGREP_DATA_DIR=$DATA

sudo shutdown -h "+$DEADMAN_MIN"  # dead-man switch first
mkdir -p "$OUT"
cd "$B" || exit 1
printf '# Showdown %s\n\nDead-man shutdown at +%s min. Bucket: %s/%s/showdown-%s/\n\n' \
  "$TAG" "$DEADMAN_MIN" "$BUCKET" "$PREFIX" "$TAG" >"$STATUS"
printf '| step | start (UTC) | end (UTC) | status | key line |\n|---|---|---|---|---|\n' >>"$STATUS"

push_status() { gcloud storage cp "$STATUS" "$BUCKET/$PREFIX/showdown-$TAG/STATUS.md" >/dev/null 2>&1 || true; }

# step NAME TIMEOUT_MIN COMMAND...: run, log, record; never stops the chain
step() {
  local name=$1 mins=$2 start end rc key log=$OUT/$1.log
  shift 2
  start=$(date -u +%T)
  echo "== $start $name (timeout ${mins} min): $*"
  timeout --kill-after=60 "${mins}m" "$B/scripts/run_and_backup.sh" -- "$@" >"$log" 2>&1
  rc=$?
  end=$(date -u +%T)
  key=$(grep -E '^\{' "$log" | tail -n 1 | cut -c1-200 | tr '|' '/')
  [[ $rc -eq 0 ]] && st=ok || st="failed ($rc$([[ $rc -eq 124 ]] && echo ', timeout'))"
  echo "== $end $name: $st"
  printf '| %s | %s | %s | %s | %s |\n' "$name" "$start" "$end" "$st" "${key:-}" >>"$STATUS"
  push_status
}

run() { uv run python -m "$@"; }
show() { run bench40m.showdown --tag "$TAG" --seeds "$SEEDS" --train-run "$TRAIN" --sim-run "$SIM" --data-dir "$DATA" \
  --method "$@"; }
restore() {
  "$B/scripts/restore.sh" --data-dir "$DATA" --levels 40 &&
    "$B/scripts/restore.sh" --data-dir "$DATA" --levels "" --runs-prefix "$PREFIX" &&
    "$B/scripts/restore.sh" --data-dir "$DATA" --levels "" --work clusters-l40-k16384 &&
    gcloud storage rsync --recursive "$BUCKET/$OSMREF" "$DATA/osmref" &&
    ls "$DATA/osmref"/*.parquet
}
# the steps run these through run_and_backup.sh, a child process: it sees them only when exported
export -f run show restore
export B DATA BUCKET PREFIX OSMREF TAG SEEDS TRAIN SIM

step setup 10 bash "$B/vm/setup.sh"
step restore 20 restore
step M0 20 show M0
step M3 20 show M3
step M1 30 show M1
step M2 35 show M2
step M4 35 show M4
step eval 15 run bench40m.showdown_eval --tag "$TAG" --osmref "$DATA/osmref" --seeds "$SEEDS" --data-dir "$DATA"
step report 5 run bench40m.showdown_report --tag "$TAG" --seeds "$SEEDS" --data-dir "$DATA" --out-dir "$OUT"

echo "== $(date -u +%T) final backup"
cp -r "$DATA/work/showdown-$TAG" "$OUT/pointers" 2>/dev/null
cp "$HOME"/bg/*.log "$OUT/" 2>/dev/null
printf '\nFinished %s; shutting down.\n' "$(date -u +%FT%TZ)" >>"$STATUS"
gcloud storage rsync --recursive "$OUT" "$BUCKET/$PREFIX/showdown-$TAG"
echo "== $(date -u +%T) shutdown"
sudo shutdown -h now
