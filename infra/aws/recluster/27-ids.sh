#!/usr/bin/env bash
# Recluster step 27-ids (27 Nov 2026), read only, on the data box: the region ids of run v3's new 40 m and 320 m
# builds, as a count and a sha256 of the sorted ids, so the switch PR can check that the agent's regions.geojson.gz
# names the same regions. Prints the ids too (25 per line).
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-27-ids}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
P=$RC/2025-${1:-v3}
for lv in 40 320; do
  bid=$(aws s3 cp --quiet "$P/done/l$lv-2025" - | awk '{print $1}')
  aws s3 cp --quiet "$P/index/l$lv-2025/$bid/manifest.json" - | python3 -c '
import hashlib, json, sys
ids = sorted(json.load(sys.stdin)["regions"])
print(sys.argv[1], len(ids), hashlib.sha256("\n".join(ids).encode()).hexdigest()[:16])
if sys.argv[1] == "l40":
    for i in range(0, len(ids), 25):
        print(" ".join(ids[i:i + 25]))
' "l$lv"
done
