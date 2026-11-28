#!/usr/bin/env bash
# Step 37-massgis-raw (28 Nov 2026): continue the MassGIS archive copy after step 36.
# Step 36 copies the files but cannot finish: MassGIS's listing has a folder key ("images/<set>/"), which the first
# version of copy-raw.sh took for a missing file "none", so every set would end as FAILED after 4 passes and no DONE.
# copy-raw.sh now skips folder keys. This step waits for step 36 to end (its copied files stay; a pass copies only
# what is missing), then runs the fixed copy-raw.sh. It deletes nothing in S3.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-37-massgis-raw}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
for i in $(seq 1440); do   # step 36 copies the first set (245 GB) and then stops on the folder key; up to 24 h
  systemctl is-active -q eg-rc-36-massgis-raw 2>/dev/null || break
  [ "$i" = 1 ] && log "waiting for step 36 to end"
  sleep 60
done
log "free disk for temp files: $(df -h /var/tmp | tail -1)"
bash "$SRC/infra/aws/massgis/copy-raw.sh"
rc=$?
log "copy-raw.sh exit $rc; DONE: $(aws s3 cp --quiet "s3://$BUCKET/massgis/raw/DONE" - 2>/dev/null | tr '\n' ' ' || true)"
exit $rc
