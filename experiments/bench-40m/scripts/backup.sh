#!/usr/bin/env bash
# Back up the ingested layers and the run outputs from the VM's local SSD to the bucket (local SSDs are lost on a
# stop or spot preemption). rsync copies only what changed, so re-running after a partial upload resumes.
# Layout mirrors docs/CONTEXT.md 5.13: layers/{year}/l{level}/{zone}/{tile_id}.{npy,json} and runs/{run_id}/.
set -euo pipefail

DATA=/mnt/data
BUCKET=gs://earthgrep-dev-layers
YEAR=2024
LEVELS="40 320"
while [[ $# -gt 0 ]]; do
  case $1 in
    --data-dir) DATA=$2; shift 2 ;;
    --bucket) BUCKET=$2; shift 2 ;;
    --year) YEAR=$2; shift 2 ;;
    --levels) LEVELS=$2; shift 2 ;;
    *) echo "usage: $0 [--data-dir DIR] [--bucket gs://B] [--year Y] [--levels \"40 320\"]" >&2; exit 2 ;;
  esac
done

for lv in $LEVELS; do
  src="$DATA/layers/$YEAR/l$lv"
  [[ -d $src ]] || { echo "missing $src" >&2; exit 1; }
  start=$(date +%s)
  gcloud storage rsync --recursive "$src" "$BUCKET/layers/$YEAR/l$lv"
  echo "l$lv: $(du -sb "$src" | cut -f1) bytes in $(( $(date +%s) - start )) s"
done
if [[ -d $DATA/runs ]]; then
  gcloud storage rsync --recursive "$DATA/runs" "$BUCKET/runs"
fi
