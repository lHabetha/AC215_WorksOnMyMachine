#!/usr/bin/env bash
# Step 38-massgis-rate (28 Nov 2026), read only: how fast the MassGIS archive copy (steps 36/37) runs. Counts the files
# and GB under massgis/raw/ twice, 5 min apart, and prints GB per hour.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-38-massgis-rate}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
count() { aws s3 ls --recursive --summarize "s3://$BUCKET/massgis/raw/" |
  awk '/Total Objects/{n=$3} /Total Size/{b=$3} END{print n+0, b+0}'; }
read -r n1 b1 < <(count); t1=$(date +%s)
log "now: $n1 files, $((b1 / 1000 ** 3)) GB in massgis/raw/"
sleep 300
read -r n2 b2 < <(count); t2=$(date +%s)
log "5 min later: $n2 files, $((b2 / 1000 ** 3)) GB; rate $(( (b2 - b1) * 3600 / (t2 - t1) / 1000 ** 3 )) GB/h," \
  "$(( (n2 - n1) * 3600 / (t2 - t1) )) files/h"
log "cpu: $(uptime); net: $(cat /proc/net/dev | awk 'NR > 2 && $1 !~ /lo:/ {printf "%s rx %.0f GB ", $1, $2 / 1e9}')"
