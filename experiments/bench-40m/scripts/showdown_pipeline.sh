#!/usr/bin/env bash
# The showdown, unattended, on a freshly started earthgrep-bench-c4d: no agent step, everything backed up, and the
# VM shuts itself down (termination action Stop: TERMINATED, not deleted).
#   tmux new-session -d -s showdown "nohup bash ~/repo/experiments/bench-40m/scripts/showdown_pipeline.sh > ~/showdown.log 2>&1"
# (not through scripts/bg.sh: the pipeline shuts the VM down itself, so a bg exit-code file would never be written)
# - Preflight (seeds file in the checkout, OSM reference in the bucket): on failure exit before anything else.
# - `sudo shutdown -h +200` next: a dead-man switch, whatever happens below.
# - setup first, before anything is written under $DATA: after a stop the local SSDs come back blank and unmounted.
# - Steps in order, each under its own timeout (175 min in all, inside the dead-man's 200). The method, eval and
#   report steps run through scripts/run_and_backup.sh (their run directories reach the bucket before the next step
#   starts); a step that fails or times out gets its (partial) run directories backed up here, and the chain goes
#   on. setup and restore write no runs and run without it (a restored run must not be re-uploaded to $PREFIX).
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
export BENCH_DATA_DIR=$DATA BENCH_BUCKET=$BUCKET BENCH_RUNS_PREFIX=$PREFIX EARTHGREP_DATA_DIR=$DATA

cd "$B" || exit 1
[[ -s $SEEDS ]] || { echo "preflight: $B/$SEEDS missing" >&2; exit 1; }
gcloud storage ls "$BUCKET/$OSMREF/" >/dev/null || { echo "preflight: $BUCKET/$OSMREF/ missing" >&2; exit 1; }

sudo shutdown -h "+$DEADMAN_MIN"  # dead-man switch
setup_start=$(date -u +%T)
echo "== $setup_start setup"
timeout --kill-after=60 10m bash "$B/vm/setup.sh" >"$HOME/showdown-setup.log" 2>&1
setup_rc=$?
[[ -f $HOME/.local/bin/env ]] && source "$HOME/.local/bin/env"  # uv: a non-interactive shell lacks ~/.local/bin
mkdir -p "$OUT" || { OUT=$HOME/showdown-$TAG; mkdir -p "$OUT"; }  # setup failed: keep the record on the boot disk
STATUS=$OUT/STATUS.md
mv "$HOME/showdown-setup.log" "$OUT/setup.log"
printf '# Showdown %s\n\nDead-man shutdown at +%s min. Bucket: %s/%s/showdown-%s/\n\n' \
  "$TAG" "$DEADMAN_MIN" "$BUCKET" "$PREFIX" "$TAG" >"$STATUS"
printf '| step | start (UTC) | end (UTC) | status | key line |\n|---|---|---|---|---|\n' >>"$STATUS"

push_status() { gcloud storage cp "$STATUS" "$BUCKET/$PREFIX/showdown-$TAG/STATUS.md" >/dev/null 2>&1 || true; }

# record NAME START RC: one STATUS row (key line = the log's last JSON line), pushed to the bucket
record() {
  local name=$1 start=$2 rc=$3 end key st
  end=$(date -u +%T)
  key=$(grep -E '^\{' "$OUT/$name.log" | tail -n 1 | cut -c1-200 | tr '|' '/')
  [[ $rc -eq 0 ]] && st=ok || st="failed ($rc$([[ $rc -eq 124 ]] && echo ', timeout'))"
  echo "== $end $name: $st"
  printf '| %s | %s | %s | %s | %s |\n' "$name" "$start" "$end" "$st" "${key:-}" >>"$STATUS"
  push_status
}

# step NAME TIMEOUT_MIN [--no-backup] COMMAND...: run, log, record; never stops the chain
step() {
  local name=$1 mins=$2 start rc wrap=("$B/scripts/run_and_backup.sh" --) marker log=$OUT/$1.log
  shift 2
  # timeout execs a program, not a shell function: without run_and_backup a child bash runs the (exported) function
  if [[ $1 == --no-backup ]]; then wrap=(bash -c '"$@"' _); shift; fi
  start=$(date -u +%T)
  echo "== $start $name (timeout ${mins} min): $*"
  marker=$(mktemp)
  timeout --kill-after=60 "${mins}m" "${wrap[@]}" "$@" >"$log" 2>&1
  rc=$?
  if [[ $rc -ne 0 && ${wrap[0]} != bash ]]; then
    # a timeout kills run_and_backup with the command: back up what the step's runs saved so far
    local d args=()
    for d in "$DATA"/runs/*/; do [[ ${d}run.json -nt $marker ]] && args+=(--run "$(basename "$d")"); done
    ((${#args[@]})) && timeout 10m "$B/scripts/backup.sh" --data-dir "$DATA" --bucket "$BUCKET" --levels "" \
      --runs-prefix "$PREFIX" "${args[@]}" >>"$log" 2>&1
  fi
  rm -f "$marker"
  record "$name" "$start" "$rc"
}

run() { uv run python -m "$@"; }
show() { run bench40m.showdown --tag "$TAG" --seeds "$SEEDS" --train-run "$TRAIN" --sim-run "$SIM" --data-dir "$DATA" \
  --method "$@"; }
restore() {
  "$B/scripts/restore.sh" --data-dir "$DATA" --levels 40 &&
    "$B/scripts/restore.sh" --data-dir "$DATA" --levels "" --runs-prefix "$PREFIX" &&
    "$B/scripts/restore.sh" --data-dir "$DATA" --levels "" --work clusters-l40-k16384 &&
    mkdir -p "$DATA/runs/$TRAIN" "$DATA/osmref" &&
    gcloud storage rsync --recursive "$BUCKET/runs/$TRAIN" "$DATA/runs/$TRAIN" &&  # centroids: old VM's prefix
    gcloud storage rsync --recursive "$BUCKET/$OSMREF" "$DATA/osmref" &&
    ls "$DATA/runs/$TRAIN/centroids-k16384.npy" "$DATA/runs/$SIM/ranges.npz" "$DATA/osmref"/*.parquet
}
# the steps run these through run_and_backup.sh, a child process: it sees them only when exported
export -f run show restore
export B DATA BUCKET PREFIX OSMREF TAG SEEDS TRAIN SIM

record setup "$setup_start" "$setup_rc"
step restore 20 --no-backup restore
step M0 30 show M0  # also builds work/valid-index-l40.npz (~5 min), which the later steps reuse
step M3 15 show M3
step M1 25 show M1
step M2 25 show M2
step M4 35 show M4
step eval 10 run bench40m.showdown_eval --tag "$TAG" --osmref "$DATA/osmref" --seeds "$SEEDS" --data-dir "$DATA"
step report 5 run bench40m.showdown_report --tag "$TAG" --seeds "$SEEDS" --data-dir "$DATA" --out-dir "$OUT"

echo "== $(date -u +%T) final backup"
cp -r "$DATA/work/showdown-$TAG" "$OUT/pointers" 2>/dev/null
printf '\nFinished %s; shutting down.\n' "$(date -u +%FT%TZ)" >>"$STATUS"
gcloud storage rsync --recursive "$OUT" "$BUCKET/$PREFIX/showdown-$TAG"
echo "== $(date -u +%T) shutdown"
sudo shutdown -h now
