#!/usr/bin/env bash
# Recluster step 26-store-progress (27 Nov 2026), read only, on the data box: how far the change store build of run v3
# is. The ops status page cuts log lines at 300 characters, which hides the build's own "progress" field, so this
# prints short lines: disk, phases, regions selected, share of cells done and minutes.
#   26-store-progress.sh [v3]
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-26-store-progress}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
P=$RC/store-2025-${1:-v3}
read -r iid type started < <(aws s3 cp --quiet "$P/VM" -)
echo "VM $iid $type started $started: $(aws ec2 describe-instances --instance-ids "$iid" \
  --query 'Reservations[0].Instances[0].State.Name' --output text)"
aws s3 cp --quiet "$P/out/machine.txt" - | grep -E '^/dev/md|^Mem:' | cut -c1-120
W=$(mktemp)
aws s3 cp --quiet "$P/out/run.log" "$W"
python3 - "$W" <<'PY'
import json, sys
sel, phases = [], []
for line in open(sys.argv[1], errors="replace"):
    i = line.find("{")
    if i < 0:
        continue
    try:
        r = json.loads(line[i:])
    except ValueError:
        continue
    m = r.get("msg", "")
    if m == "select done":
        sel.append(r)
    elif m in ("select start", "select resume", "select all done", "train done", "assign done", "radius done", "build done") or m.endswith(" start"):
        phases.append(f"{r.get('ts', '')[:16]} {m} " + json.dumps({k: v for k, v in r.items() if k in ("regions", "cells", "workers", "minutes", "regions_left")})[:160])
for p in phases[-8:]:
    print(p)
if sel:
    last = sel[-1]
    print(f"select: {len(sel)} regions done, progress {last.get('progress')}, {last.get('minutes')} min, last {last.get('region')} at {last.get('ts', '')[:16]}")
PY
