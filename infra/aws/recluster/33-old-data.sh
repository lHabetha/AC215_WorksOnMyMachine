#!/usr/bin/env bash
# Recluster step 33-old-data (28 Nov 2026), read only, on the data box: the old data Linus asked about deleting (asked,
# nothing is deleted here). Per run under history/build/: size by top folder, DONE marker, the store's build_id. Per
# build of index/l40-2025/: size and build id. And the storage class mix of each (Standard vs Standard-IA), for cost.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-33-old-data}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
D=s3://$BUCKET
T=$(mktemp -d)
log "history/build runs: size by folder (GB), DONE, store build_id"
aws s3api list-objects-v2 --bucket "$BUCKET" --prefix history/build/ \
  --query 'Contents[].[Key,Size,StorageClass]' --output text >"$T/hb.txt"
awk '{split($1, a, "/"); k = a[3] "/" a[4]; s[k] += $2; c[k] += 1; if ($3 != "STANDARD") ia[a[3]] += $2; r[a[3]] += $2}
  END {for (k in s) printf "%-44s %8.1f GB %6d obj\n", k, s[k] / 1e9, c[k]
       for (x in r) printf "%-44s %8.1f GB total, %5.1f GB not Standard\n", x " (run)", r[x] / 1e9, ia[x] / 1e9}' "$T/hb.txt" | sort
for run in $(awk '{split($1, a, "/"); print a[3]}' "$T/hb.txt" | sort -u); do
  id=$(aws s3 cp --quiet "$D/history/build/$run/store/manifest.json" - 2>/dev/null | sed -n 's/.*"build_id": *"\([^"]*\)".*/\1/p' | head -1)
  done_=$(aws s3 ls "$D/history/build/$run/DONE" >/dev/null 2>&1 && echo DONE || echo no-DONE)
  echo "$run: $done_ store=${id:-none}"
done
log "index/l40-2025 builds"
aws s3api list-objects-v2 --bucket "$BUCKET" --prefix index/l40-2025/ --query 'Contents[].[Key,Size,StorageClass]' \
  --output text | awk '{split($1, a, "/"); s[a[3]] += $2; if ($3 != "STANDARD") ia[a[3]] += $2}
  END {for (k in s) printf "%-56s %8.1f GB, %6.1f GB not Standard\n", k, s[k] / 1e9, ia[k] / 1e9}'
log "storage class of index/l40 older years (sample of 2024)"
aws s3api list-objects-v2 --bucket "$BUCKET" --prefix index/l40-2024/ --query 'Contents[].[Size,StorageClass]' \
  --output text | awk '{s[$2] += $1} END {for (k in s) printf "%s %.1f GB\n", k, s[k] / 1e9}'
log "references to old ids in the repo (main)"
grep -rln "20261105T182442Z\|20261026T062643Z" "$SRC" --include=*.md --include=*.env --include=*.py --include=*.sh \
  --include=*.yml 2>/dev/null | sed "s|$SRC/||" | head -15
rm -rf "$T"
log "done"
