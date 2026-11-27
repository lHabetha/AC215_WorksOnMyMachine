#!/usr/bin/env bash
# Recluster step 22-diag (26 Nov 2026), read only, on the data box: a progress snapshot of run v3 for the ops status
# page. The step log shows only run.log's last line, which stays on "build l40-2025" for hours while the build runs;
# this prints the VM's state and the tail of the build's own output (out/build-l40.out), plus disk and memory.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-22-diag}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
P=$RC/2025-${1:-v3}
read -r iid type started < <(aws s3 cp --quiet "$P/VM" -)
echo "VM $iid $type started $started: $(aws ec2 describe-instances --instance-ids "$iid" \
  --query 'Reservations[0].Instances[0].State.Name' --output text)"
aws s3 cp --quiet "$P/out/machine.txt" - | grep -E '^/dev/md|^Mem:' | cut -c1-120
aws s3 cp --quiet "$P/out/run.log" - | grep -E 'disk|regions|old file' | head -4 | cut -c1-200
aws s3 ls "$P/out/" | awk '{print "  out/" $4, $3}'
echo "-- build-l40.out (last 14 lines)"
aws s3 cp --quiet "$P/out/build-l40.out" - | tail -14 | cut -c1-220
