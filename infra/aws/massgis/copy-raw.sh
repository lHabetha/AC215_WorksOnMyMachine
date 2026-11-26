#!/usr/bin/env bash
# Runs ON the data box (infra/aws/ops/run.sh infra/aws/massgis/copy-raw.sh). Copies every MassGIS aerial year in
# years.txt (sent inline below) from MassGIS's public bucket (us-east-1) to our archive
# s3://earthgrep-data-094028239533-usw2/massgis/raw/<prefix>/, as a server-side copy (no bytes pass through the box),
# Infrequent Access (an archive: read once per NVMe refill). Safe to run again: `aws s3 sync` skips files already there.
# It never deletes anything. At the end it writes massgis/raw/DONE with the file count and bytes per set.
set -euo pipefail
SRC=s3://download.massgis.digital.mass.gov/images
DST=s3://earthgrep-data-094028239533-usw2/massgis/raw
SETS="coq2025_jp2 coq2023_15cm_jp2 coq2021_15cm_jp2 coq2019_15cm_jp2 coq2013_30cm_jp2 coq2008_30cm_sid
coq2008_15cm_sid coq2005_hm_jp2_lossy coq2001_hm_sid bwoq90s_hm_sid"
log() { echo "$(date -u +%FT%TZ) [massgis-copy] $*"; }
aws configure set default.s3.max_concurrent_requests 64
summary=$(mktemp)
for s in $SETS; do
  log "copying $s"
  t0=$(date +%s)
  for try in 1 2 3 4; do
    if aws s3 sync --only-show-errors --source-region us-east-1 --region us-west-2 --storage-class STANDARD_IA \
      "$SRC/$s/" "$DST/$s/"; then break; fi
    [ "$try" = 4 ] && { log "FAILED: $s after 4 tries"; exit 1; }
    log "retry $try for $s in $((try * 60)) s"
    sleep $((try * 60))
  done
  read -r n bytes < <(aws s3 ls --recursive --summarize "$DST/$s/" |
    awk '/Total Objects/{n=$3} /Total Size/{b=$3} END{print n+0, b+0}')
  log "done $s: $n files, $((bytes / 1000 ** 3)) GB in $(($(date +%s) - t0)) s"
  echo "$s $n $bytes" >>"$summary"
done
{ echo "# <set> <files> <bytes>, copied $(date -u +%FT%TZ) from $SRC"; cat "$summary"; } | aws s3 cp --quiet - "$DST/DONE"
log "all sets copied; $DST/DONE written"
