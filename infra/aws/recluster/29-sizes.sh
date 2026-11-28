#!/usr/bin/env bash
# Recluster step 29-sizes (28 Nov 2026), read only, on the data box: how much is stored in S3 after the switch, by
# prefix, and how big the parts are that the search box keeps on its NVMe (hot regions of the serving builds). The data
# box cannot reach the search box, so the NVMe side is computed from the same S3 files and the hot-countries list.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-29-sizes}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
D=s3://$BUCKET
T=$(mktemp -d)
log "top level of $D: $(aws s3 ls "$D/" 2>&1 | awk '{print $NF}' | tr '\n' ' ' | head -c 250)"
: >"$T/all.ls"
for p in index history massgis imagery osm; do
  aws s3 ls --recursive "$D/$p/" >>"$T/all.ls" 2>"$T/$p.err" || echo "$p/: $(head -c 200 "$T/$p.err")"
done
# one line per kind of data (the tail of the step's log on the ops page shows 40 lines)
awk '{n = split($4, a, "/"); k = a[1]
  if (a[1] == "index") k = (a[2] == "l40-2025") ? "index/l40-2025 (live builds)" : (a[2] ~ /^l40-/) ? "index/l40 older years" : (a[2] ~ /^l320-/) ? "index/l320 all years" : "index/other"
  else if (a[1] == "history" && a[2] == "recluster") k = "history/recluster/" ((a[3] ~ /^(2025-v3|store-2025-v3|supp)$/) ? a[3] : "other (v1, logs, gate)")
  else if (a[1] == "history") k = "history/" a[2]
  else k = a[1] "/" ((n > 2) ? a[2] : "(files)")
  s[k] += $3; c[k]++; t += $3}
  END {for (k in s) printf "%-46s %9.1f GB %9d obj\n", k, s[k] / 1e9, c[k]; printf "%-46s %9.1f GB\n", "TOTAL listed", t / 1e9}' \
  "$T/all.ls" | sort
mapfile -t hot < <(sed 's/#.*//' "$SRC/src/common/earthgrep/data/hot_countries.txt" | tr -d ' \t\r' | grep -E '^[A-Z]{2}$')
H=" ${hot[*]} "
split() {   # split LABEL PREFIX: hot and cold bytes of the region files (<CC>.x or <CC>-<sub>.x) under PREFIX
  aws s3 ls --recursive "$1/" 2>/dev/null | awk -v h="$H" -v l="$2" '{n = $4; sub(/.*\//, "", n)
    if (n ~ /^[A-Z][A-Z][-.]/) { if (index(h, " " substr(n, 1, 2) " ")) hot += $3; else cold += $3 } else other += $3}
    END {printf "%-44s hot %8.1f GB  cold %8.1f GB  shared %6.1f GB\n", l, hot / 1e9, cold / 1e9, other / 1e9}'
}
log "serving builds (search box /health at 10:59 PM ET 27 Nov)"
split "$RC/2025-v3/index/l40-2025/aef-v1-2025-l40-k65536-rc-20261126T201436Z" "l40-2025 new (v3)"
old=$(aws s3 ls "$D/index/l40-2025/" | awk '{print $2}' | tr -d / | grep 20261026T062643Z | head -1)
[ -n "$old" ] && split "$D/index/l40-2025/$old" "l40-2025 old (26 Oct, still on the NVMe?)"
split "$RC/store-2025-v3/store" "change store new (v3)"
for y in $(seq 2017 2025); do
  for p in "$RC/2025-v3/index" "$D/index"; do
    b=$(aws s3 ls "$p/l320-$y/" 2>/dev/null | awk '{print $2}' | tr -d / | sort | tail -1)
    [ -n "$b" ] && { aws s3 ls --recursive "$p/l320-$y/$b/"; break; }
  done
done 2>/dev/null | awk '{s += $3} END {printf "%-44s all regions %8.1f GB (all on the NVMe)\n", "l320 serving builds, 9 years", s / 1e9}'
log "ops bucket (what this role may list)"
for p in backups/postgres logs/data; do
  aws s3 ls --recursive --summarize "s3://earthgrep-ops-$ACCOUNT-usw2/$p/" 2>&1 | tail -2 | tr '\n' ' '; echo " <- $p"
done
log "CloudWatch bucket sizes (daily metric)"
for b in "$BUCKET" "earthgrep-ops-$ACCOUNT-usw2" "earthgrep-test-$ACCOUNT-usw2"; do
  for c in StandardStorage; do
    v=$(aws cloudwatch get-metric-statistics --namespace AWS/S3 --metric-name BucketSizeBytes \
      --dimensions Name=BucketName,Value="$b" Name=StorageType,Value="$c" --start-time "$(date -u -d '-3 days' +%FT%TZ)" \
      --end-time "$(date -u +%FT%TZ)" --period 86400 --statistics Average --query 'sort_by(Datapoints,&Timestamp)[-1].Average' \
      --output text 2>&1 | head -c 200)
    echo "$b $c $v"
  done
done
rm -rf "$T"
log "done"
