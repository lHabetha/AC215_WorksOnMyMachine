#!/usr/bin/env bash
# Recluster step 30: the change store rebuilt over the new layers (vm-store.sh). Runs ON the data box (runner.sh,
# go/30-store):  30-store.sh [--year 2025] [--hours 18] [--types "i4i.32xlarge ..."]
# Waits until step 10 (new newest year) and step 20 (older years of the added countries) are DONE, then one
# eg-history-build VM. Output: s3://<data>/history/recluster/store-<year>-v1/store/ (the live store is untouched).
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=30-store
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
COMMIT=${RC_COMMIT:-unknown}
YEAR=2025 HOURS=18 TYPES="i4i.32xlarge i7ie.24xlarge i4i.16xlarge"
while [ $# -gt 0 ]; do
  case $1 in
    --year) YEAR=$2; shift ;;
    --hours) HOURS=$2; shift ;;
    --types) TYPES=$2; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
PREFIX=$RC/store-$YEAR-v1
exec 9>/run/eg-rc-$STEP.lock
flock -n 9 || { log "already running"; exit 1; }
if aws s3 ls "$PREFIX/DONE" >/dev/null 2>&1; then log "already done: $PREFIX"; exit 0; fi
wait_for "$RC/$YEAR-v1/DONE" 30
wait_for "$RC/supp/DONE" 30
code_up
ud=$(mktemp)
userdata vm-store.sh "$ud"
run_vm_retry "$ud" eg-recluster-store "$HOURS" "$TYPES"
aws s3 cp --quiet "$PREFIX/out/summary.json" - 2>/dev/null || true
