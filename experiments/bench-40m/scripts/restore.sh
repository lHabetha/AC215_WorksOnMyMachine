#!/usr/bin/env bash
# Restore layers from the bucket onto a fresh /mnt/data (after vm/setup.sh), e.g. after a spot preemption.
# --zone restores a single UTM zone; that is how the restore time is measured without a second full copy on disk.
set -euo pipefail

DATA=/mnt/data
BUCKET=gs://earthgrep-dev-layers
YEAR=2024
LEVELS="40 320"
ZONE=""
while [[ $# -gt 0 ]]; do
  case $1 in
    --data-dir) DATA=$2; shift 2 ;;
    --bucket) BUCKET=$2; shift 2 ;;
    --year) YEAR=$2; shift 2 ;;
    --levels) LEVELS=$2; shift 2 ;;
    --zone) ZONE=$2; shift 2 ;;
    *) echo "usage: $0 [--data-dir DIR] [--bucket gs://B] [--year Y] [--levels \"40 320\"] [--zone 14N]" >&2; exit 2 ;;
  esac
done

for lv in $LEVELS; do
  rel="layers/$YEAR/l$lv${ZONE:+/$ZONE}"
  mkdir -p "$DATA/$rel"
  start=$(date +%s)
  gcloud storage rsync --recursive "$BUCKET/$rel" "$DATA/$rel"
  echo "$rel: $(du -sb "$DATA/$rel" | cut -f1) bytes in $(( $(date +%s) - start )) s"
done
