#!/usr/bin/env bash
# Recluster step 24-gate-detail (27 Nov 2026), read only, on the data box: which kept regions of run v3 have another
# cell count than the live build (live, new, difference), and the one sampled cell outside its region polygon.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=24-gate-detail
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
P=$RC/2025-v3
for lv in 40 320; do
  echo "-- l$lv: region live new diff"
  aws s3 cp --quiet "$P/gate-l$lv.json" - | python3 -c "
import json, sys
d = json.load(sys.stdin)['checks']['cells']['differ']
for r, (a, b) in sorted(d.items(), key=lambda x: -abs((x[1][1] or 0) - x[1][0])):
    print(r, a, b, (b or 0) - a, '%.4f%%' % (100.0 * ((b or 0) - a) / a))
"
done
echo "-- l40 region_check"
aws s3 cp --quiet "$P/out/verify-l40.json" - | python3 -c "
import json, sys
print(json.dumps(json.load(sys.stdin).get('region_check'))[:900])
"
