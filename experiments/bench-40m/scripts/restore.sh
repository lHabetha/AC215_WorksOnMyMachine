#!/usr/bin/env bash
# Restore layers and run outputs from the bucket onto a fresh /mnt/data (after vm/setup.sh), e.g. after a spot
# preemption. --utm-zone restores a single UTM zone of the layers: that is how the restore time is measured without
# a second full copy on disk. VM only (gcloud runs as the VM's service account).
set -euo pipefail

DATA=/mnt/data
BUCKET=gs://earthgrep-dev-layers
YEAR=2024
LEVELS="40 320"
WORK=""
UTM_ZONE=""
RUNS_PREFIX=runs
while [[ $# -gt 0 ]]; do
  case $1 in
    --data-dir) DATA=$2; shift 2 ;;
    --bucket) BUCKET=$2; shift 2 ;;
    --year) YEAR=$2; shift 2 ;;
    --levels) LEVELS=$2; shift 2 ;;
    --work) WORK=$2; shift 2 ;;
    --utm-zone) UTM_ZONE=$2; shift 2 ;;
    --runs-prefix) RUNS_PREFIX=$2; shift 2 ;;
    *) echo "usage: $0 [--data-dir DIR] [--bucket gs://B] [--year Y] [--levels \"40 320\"] [--utm-zone 14N]" \
         "[--work clusters-k16384] [--runs-prefix P]" >&2
       exit 2 ;;
  esac
done
grep -q "Google Compute Engine" /sys/class/dmi/id/product_name 2>/dev/null || { echo "run this on the VM" >&2; exit 1; }

# Sidecars last, as in backup.sh: an interrupted restore never leaves a .json (= "tile complete") without its .npy.
sync_tree() {
  gcloud storage rsync --recursive --exclude='.*\.(json|tmp)$' "$1" "$2"
  gcloud storage rsync --recursive --exclude='.*\.tmp$' "$1" "$2"
}

for lv in $LEVELS; do
  rel="layers/$YEAR/l$lv${UTM_ZONE:+/$UTM_ZONE}"
  mkdir -p "$DATA/$rel"
  start=$(date +%s)
  sync_tree "$BUCKET/$rel" "$DATA/$rel"
  [[ -n $(ls -A "$DATA/$rel") ]] || { echo "nothing restored into $DATA/$rel (wrong year, level or zone?)" >&2; exit 1; }
  echo "$rel: synced in $(( $(date +%s) - start )) s ($(du -sb "$DATA/$rel" | cut -f1) bytes on disk)"
done
top=$(gcloud storage ls "$BUCKET/")  # fails loudly on auth or bucket errors
if [[ -z $UTM_ZONE ]] && grep -q "/$RUNS_PREFIX/\$" <<<"$top"; then
  mkdir -p "$DATA/runs"
  sync_tree "$BUCKET/$RUNS_PREFIX" "$DATA/runs"  # every prefix restores into the one local runs/ (run ids are unique)
fi
if [[ -n $WORK ]]; then
  mkdir -p "$DATA/work/$WORK"
  start=$(date +%s)
  sync_tree "$BUCKET/work/$WORK" "$DATA/work/$WORK"
  [[ -n $(ls -A "$DATA/work/$WORK") ]] || { echo "nothing restored into $DATA/work/$WORK" >&2; exit 1; }
  echo "work/$WORK: synced in $(( $(date +%s) - start )) s ($(du -sb "$DATA/work/$WORK" | cut -f1) bytes on disk)"
fi
