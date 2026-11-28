#!/usr/bin/env bash
# Step 36-massgis-raw (28 Nov 2026): finish the MassGIS archive in S3 with the fixed copy-raw.sh.
# Step 35 found the cause: the server-side copy MassGIS (us-east-1) -> our bucket (us-west-2) fails with
# "VPC endpoints do not support cross-region requests", so copy-raw.sh never wrote massgis/raw/DONE and the search box
# job eg-job-to-nvme still waits for it. copy-raw.sh now routes each file through the box. It deletes nothing in S3.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-36-massgis-raw}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
for i in $(seq 120); do   # step 35 runs the old copy until its retries end (minutes)
  systemctl is-active -q eg-rc-35-massgis-raw 2>/dev/null || systemctl is-active -q eg-job-copy-raw 2>/dev/null || break
  [ "$i" = 1 ] && log "waiting for step 35 / eg-job-copy-raw to end"
  sleep 60
done
log "free disk for temp files: $(df -h /var/tmp | tail -1)"
bash "$SRC/infra/aws/massgis/copy-raw.sh"
rc=$?
log "copy-raw.sh exit $rc; DONE: $(aws s3 cp --quiet "s3://$BUCKET/massgis/raw/DONE" - 2>/dev/null | tr '\n' ' ' || true)"
exit $rc
