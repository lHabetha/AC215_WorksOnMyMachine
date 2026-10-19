#!/usr/bin/env bash
# Back up the ingested layers and the run outputs from the VM's local SSD to the bucket (local SSDs are lost on a
# stop or spot preemption). rsync copies only what changed, so re-running after a partial upload resumes.
# Layout mirrors docs/CONTEXT.md 5.13: layers/{year}/l{level}/{zone}/{tile_id}.{npy,json} and runs/{run_id}/.
# VM only: it runs gcloud as the VM's service account (the Mac's gcloud configs are never involved).
set -euo pipefail

DATA=/mnt/data
BUCKET=gs://earthgrep-dev-layers
YEAR=2024
LEVELS="40 320"
WORK=""
RUNS_PREFIX=runs
RUNS=()
while [[ $# -gt 0 ]]; do
  case $1 in
    --data-dir) DATA=$2; shift 2 ;;
    --bucket) BUCKET=$2; shift 2 ;;
    --year) YEAR=$2; shift 2 ;;
    --levels) LEVELS=$2; shift 2 ;;
    --work) WORK=$2; shift 2 ;;
    --runs-prefix) RUNS_PREFIX=$2; shift 2 ;;
    --run) RUNS+=("$2"); shift 2 ;;
    *) echo "usage: $0 [--data-dir DIR] [--bucket gs://B] [--year Y] [--levels \"40 320\" | \"\"]" \
         "[--work clusters-k16384] [--runs-prefix P] [--run RUN_ID ...]" >&2
       exit 2 ;;
  esac
done
# BENCH_DMI_FILE: tests point the GCE check at a file of their own (tests/test_scripts.py).
grep -q "Google Compute Engine" "${BENCH_DMI_FILE:-/sys/class/dmi/id/product_name}" 2>/dev/null ||
  { echo "run this on the VM" >&2; exit 1; }

# earthgrep.layers writes .npy first and .json last, and a .json marks a tile complete. rsync has no order, so
# sidecars go in a second pass: an interrupted backup never holds a .json without its .npy. *.tmp are partial writes.
# $3: extra exclude regex (optional)
sync_tree() {
  local x=${3:+|$3}
  gcloud storage rsync --recursive --exclude=".*\.(json|tmp)\$$x" "$1" "$2"
  gcloud storage rsync --recursive --exclude=".*\.tmp\$$x" "$1" "$2"
}

for lv in $LEVELS; do
  src="$DATA/layers/$YEAR/l$lv"
  [[ -d $src ]] || { echo "missing $src" >&2; exit 1; }
  start=$(date +%s)
  sync_tree "$src" "$BUCKET/layers/$YEAR/l$lv"
  echo "l$lv: synced in $(( $(date +%s) - start )) s ($(du -sb "$src" | cut -f1) bytes on disk)"
done
# A second machine restores the shared runs/ (other runs) next to its own. With --runs-prefix P (e.g.
# runs-c4d-highmem-64-lssd) only runs that are not already under runs/ in the bucket go to P/, so objects of other
# machines are never rewritten.
# --run ID (repeatable; scripts/run_and_backup.sh): only these run directories, each to P/ID.
if ((${#RUNS[@]})); then
  for r in "${RUNS[@]}"; do
    [[ -d $DATA/runs/$r ]] || { echo "missing $DATA/runs/$r" >&2; exit 1; }
    sync_tree "$DATA/runs/$r" "$BUCKET/$RUNS_PREFIX/$r"
  done
elif [[ -d $DATA/runs ]]; then
  skip=""
  if [[ $RUNS_PREFIX != runs ]]; then
    skip=$(gcloud storage ls "$BUCKET/runs/" | awk -F/ 'NF > 1 { print $(NF-1) }' | paste -sd'|' -)
    skip=${skip:+^($skip)/}
  fi
  sync_tree "$DATA/runs" "$BUCKET/$RUNS_PREFIX" "$skip"
fi
# --work NAME: also a resume/derived directory under work/ (e.g. clusters-k16384: top2, order-*, offsets-*,
# assign-meta.json), so another VM can use it without recomputing. Layers are skipped when only --work is wanted
# by passing --levels "".
if [[ -n $WORK ]]; then
  [[ -d $DATA/work/$WORK ]] || { echo "missing $DATA/work/$WORK" >&2; exit 1; }
  start=$(date +%s)
  sync_tree "$DATA/work/$WORK" "$BUCKET/work/$WORK"
  echo "work/$WORK: synced in $(( $(date +%s) - start )) s ($(du -sb "$DATA/work/$WORK" | cut -f1) bytes on disk)"
fi
