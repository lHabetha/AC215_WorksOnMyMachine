#!/usr/bin/env bash
# Recluster step 13-diag (26 Nov 2026), read only, on the data box: why step 30 (store v1) ran out of disk, and how
# many regions each candidate regions file has. Prints a short report for the ops status page.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=13-diag
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
W=$(mktemp -d)
for p in 2025-v1 store-2025-v1 supp; do
  aws s3 cp --quiet "$RC/$p/out/machine.txt" "$W/m" 2>/dev/null || { echo "$p: no machine.txt"; continue; }
  echo "$p: vm $(aws s3 cp --quiet "$RC/$p/VM" - 2>/dev/null | head -c 60) cpus $(head -1 "$W/m")" \
    "mem $(awk '/^Mem:/{print $2}' "$W/m")G; nvme $(grep -c 'nvme.n1 ' "$W/m"); md0 $(grep -c '^md0' "$W/m")"
  grep -E '^/dev|^Filesystem' "$W/m" | sed "s/^/  $p df: /"
done
aws s3 cp --quiet "$RC/store-2025-v1/out/run.log" "$W/r" 2>/dev/null &&
  grep -vE '"assign done"|"select done"' "$W/r" | grep -iE 'start|disk|space|error|regions|layer' | head -12 | cut -c1-220
for f in "$RC/2025-v1/regions-old.parquet" "$RC/2025-v1/regions.parquet" "s3://$BUCKET/osm/regions.parquet"; do
  aws s3 cp --quiet "$f" "$W/$(basename "$(dirname "$f")")-$(basename "$f")"
done
docker run --rm -v "$W:/w" python:3.12-slim bash -c 'pip install -q pyarrow >/dev/null 2>&1 && python -c "
import glob, pyarrow.parquet as pq
for f in sorted(glob.glob(\"/w/*.parquet\")):
    t = pq.read_table(f, columns=[\"region\", \"country\"])
    print(f[3:], t.num_rows, \"regions\", len(set(t.column(\"country\").to_pylist())), \"countries\", pq.read_schema(f).names)
"' 2>&1 | tail -5
live=$(aws s3 ls "s3://$BUCKET/index/l40-2025/" | awk '/PRE /{print $2}' | tr -d / | sort | tail -1)
aws s3 cp --quiet "s3://$BUCKET/index/l40-2025/$live/manifest.json" - |
  python3 -c "import json,sys; m=json.load(sys.stdin); print('live', '$live', len(m['regions']), 'regions')"
rm -rf "$W"
