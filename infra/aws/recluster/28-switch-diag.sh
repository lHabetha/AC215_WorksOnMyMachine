#!/usr/bin/env bash
# Recluster step 28-switch-diag (28 Nov 2026), read only, on the data box. The search box switch (vm/switch.sh,
# started 27 Nov 5:13 PM ET) has not removed the old change store after hours. The data box cannot reach the search
# box, so this replays history-sync's checks (infra/aws/search/vm/history-sync.sh) against the store in S3: the
# manifest and its build_id (the same sed | head pipeline under pipefail), and the bytes it would copy (hot regions).
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-28-switch-diag}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
KEY=$(grep -E '^EARTHGREP_HISTORY_STORE_KEY=' "$SRC/infra/aws/search/sources.env" | cut -d= -f2- | tr -d '"')
S=s3://$BUCKET/${KEY%/}
log "store key $KEY"
aws s3 ls "$S/manifest.json"; echo "ls rc=$?"
tmp=$(mktemp)
aws s3 cp --quiet "$S/manifest.json" "$tmp"; echo "cp rc=$?"
echo "manifest bytes $(wc -c <"$tmp"), lines $(wc -l <"$tmp"), \"build_id\" matches $(grep -o '"build_id"' "$tmp" | wc -l)"
head -c 400 "$tmp"; echo
id=$(aws s3 cp --quiet "$S/manifest.json" - | sed -n 's/.*"build_id": *"\([^"]*\)".*/\1/p' | head -1)
echo "id pipeline rc=$? id=$id"
mapfile -t hot < <(sed 's/#.*//' "$SRC/src/common/earthgrep/data/hot_countries.txt" | tr -d ' \t\r' | grep -E '^[A-Z]{2}$')
hot_list=" ${hot[*]} "
aws s3 ls --recursive "$S/" >"$tmp.ls"; echo "ls recursive rc=$? objects $(wc -l <"$tmp.ls")"
awk -v hot="$hot_list" '{n = $4; sub(/.*\//, "", n); all += $3
  if (hot != "  " && n ~ /^[A-Z][A-Z][-.]/ && index(hot, " " substr(n, 1, 2) " ") == 0) next; s += $3}
  END {printf "need (hot) %.0f GB of %.0f GB\n", s / 1e9, all / 1e9}' "$tmp.ls"
awk '{n = $4; sub(/.*\//, "", n); print n}' "$tmp.ls" | grep -vE '^[A-Z][A-Z][-.]' | head -20
log "done"
