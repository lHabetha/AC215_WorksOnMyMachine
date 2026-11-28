#!/usr/bin/env bash
# Step 35-massgis-raw (28 Nov 2026): why s3://<data>/massgis/raw/DONE is missing, then finish the archive.
# The search box job eg-job-to-nvme waits for that DONE file, which infra/aws/massgis/copy-raw.sh writes at its end.
# 1. Read only: DONE, objects and bytes per set against years.txt, the state and last log lines of the data box job
#    eg-job-copy-raw (and its log in the ops bucket).
# 2. Unless eg-job-copy-raw still runs: run copy-raw.sh again. `aws s3 sync` copies only what is missing (server side,
#    MassGIS bucket -> ours), deletes nothing, and writes DONE at the end.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-35-massgis-raw}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
RAW=s3://$BUCKET/massgis/raw
OPS=s3://earthgrep-ops-$ACCOUNT-usw2/logs/data/jobs
log "DONE: $(aws s3 cp --quiet "$RAW/DONE" - 2>/dev/null | tr '\n' ' ' || true)"
log "job eg-job-copy-raw: $(systemctl show eg-job-copy-raw -p ActiveState -p Result -p ExecMainExitTimestamp 2>/dev/null |
  tr '\n' ' ')"
journalctl -u eg-job-copy-raw -o cat --no-pager 2>/dev/null | grep -v 'Ignoring unknown escape' | tail -n 8
last=$(aws s3 ls "$OPS/" 2>/dev/null | awk '/copy-raw/{print $4}' | sort | tail -1)
if [ -n "$last" ]; then
  log "ops log $last:"
  aws s3 cp --quiet "$OPS/$last" - | grep -v 'Ignoring unknown escape' | tail -n 8
fi
grep -v '^#' "$SRC/infra/aws/massgis/years.txt" | while read -r set _ _ files _; do
  [ -n "$set" ] || continue
  read -r n bytes < <(aws s3 ls --recursive --summarize "$RAW/$set/" |
    awk '/Total Objects/{n=$3} /Total Size/{b=$3} END{print n+0, b+0}')
  log "set $set: $n of $files files, $((bytes / 1000 ** 3)) GB"
done
if systemctl is-active -q eg-job-copy-raw 2>/dev/null; then
  log "eg-job-copy-raw still runs; not starting a second copy"
  exit 0
fi
log "running copy-raw.sh (copies only what is missing, then writes DONE)"
bash "$SRC/infra/aws/massgis/copy-raw.sh"
rc=$?
log "copy-raw.sh exit $rc; DONE: $(aws s3 cp --quiet "$RAW/DONE" - 2>/dev/null | tr '\n' ' ' || true)"
exit $rc
