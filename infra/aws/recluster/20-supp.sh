#!/usr/bin/env bash
# Recluster step 20: the older years (2017..YEAR-1, 40 m and 320 m) of the 8 countries added on 26 Nov 2026, assigned to
# each year's live centroids (vm-supp.sh). Runs ON the data box (runner.sh, go/20-supp):
#   20-supp.sh [--year 2025] [--hours 16] [--types "i4i.8xlarge ..."]
# Waits for step 10's regions.parquet (written in its first minutes), then one eg-history-build VM.
# Output: s3://<data>/history/recluster/supp/. It can run beside step 10 when the vCPU quota allows (it retries).
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=20-supp
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
COMMIT=${RC_COMMIT:-unknown}
YEAR=2025 HOURS=16 TYPES="i4i.8xlarge r6id.8xlarge i4i.4xlarge r7i.8xlarge"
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
PREFIX=$RC/supp
exec 9>/run/eg-rc-$STEP.lock
flock -n 9 || { log "already running"; exit 1; }
if aws s3 ls "$PREFIX/DONE" >/dev/null 2>&1; then log "already done: $PREFIX"; exit 0; fi
wait_for "$RC/$YEAR-v1/regions.parquet" 24
code_up
ud=$(mktemp)
userdata vm-supp.sh "$ud"
run_vm_retry "$ud" eg-recluster-supp "$HOURS" "$TYPES"
log "supplements: $(aws s3 ls "$PREFIX/done/" | awk '{print $4}' | tr '\n' ' ')"
