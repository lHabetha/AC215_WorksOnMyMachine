#!/usr/bin/env bash
# Runs ON the data box (infra/aws/ops/run.sh infra/aws/ops/copy-index.sh [current year]): server-side copy of the
# world-build index (s3://earthgrep-test-…/worldbuild/index/<layer>/<build>/) into s3://earthgrep-data-…/index/.
# 40 m layers before the current year go to STANDARD_IA, the rest STANDARD. Re-runnable: sync skips what is there,
# and manifest.json is copied last, so a layer counts as present (index-sync, search) only once it is complete.
# Ends with a per-layer check (objects and bytes equal) and exits non-zero if any layer differs.
set -uo pipefail
CURRENT=${1:-2025}
SRC=s3://earthgrep-test-094028239533-usw2/worldbuild/index
DST=s3://earthgrep-data-094028239533-usw2/index
aws configure set default.s3.max_concurrent_requests 32
log() { echo "$(date -u +%FT%TZ) $*"; }

one() {
  local layer=$1 build class=STANDARD
  build=$(aws s3 ls "$SRC/$layer/" | awk '{print $2}' | tr -d / | tail -1)
  case $layer in "l40-$CURRENT" | l320-*) ;; l40-*) class=STANDARD_IA ;; esac
  log "start $layer/$build $class"
  aws s3 sync --only-show-errors --storage-class "$class" --exclude manifest.json \
    "$SRC/$layer/$build/" "$DST/$layer/$build/" &&
    aws s3 cp --only-show-errors --storage-class "$class" \
      "$SRC/$layer/$build/manifest.json" "$DST/$layer/$build/manifest.json" &&
    log "copied $layer" || log "FAILED $layer"
}
summary() { aws s3 ls --recursive --summarize "$1" | awk '/Total Objects/{o=$3} /Total Size/{s=$3} END{print o, s}'; }

layers=$(aws s3 ls "$SRC/" | awk '{print $2}' | tr -d /)
for layer in $layers; do one "$layer" & done   # 18 layers in parallel, 32 requests each
wait

bad=0
for layer in $layers; do
  build=$(aws s3 ls "$SRC/$layer/" | awk '{print $2}' | tr -d / | tail -1)
  a=$(summary "$SRC/$layer/$build/") b=$(summary "$DST/$layer/$build/")
  if [ "$a" = "$b" ]; then log "ok $layer/$build ($a)"; else log "MISMATCH $layer/$build src=($a) dst=($b)"; bad=1; fi
done
exit $bad
