#!/usr/bin/env bash
# Recluster step 34-old-runs (28 Nov 2026), read only: step 33's per-folder list was too long for the ops page. One
# line per run under history/build/ and per second-level folder of it (store, scratch, ...), with storage class.
set -uo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-34-old-runs}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
aws s3api list-objects-v2 --bucket "$BUCKET" --prefix history/build/ \
  --query 'Contents[].[Key,Size,StorageClass,LastModified]' --output text |
  awk '{n = split($1, a, "/"); run = a[3]; sub_ = (n > 4) ? a[4] : "(files)"; k = run " " sub_
    s[k] += $2; c[k]++; r[run] += $2; cl[run " " $3] += $2; if ($4 > last[run]) last[run] = $4}
    END {for (k in s) if (c[k] > 0) printf "  %-40s %8.1f GB %6d obj\n", k, s[k] / 1e9, c[k]
         for (x in r) printf "RUN %-36s %8.1f GB, last write %s\n", x, r[x] / 1e9, substr(last[x], 1, 10)
         for (k in cl) printf "CLASS %-34s %8.1f GB\n", k, cl[k] / 1e9}' | sort | awk '!/^  sel / || ++n <= 3'
log "done"
