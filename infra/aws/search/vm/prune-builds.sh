#!/usr/bin/env bash
# Runs ON the search box, as root (sent by `infra/aws/search/deploy.sh prune` over SSM). Removes the index builds on the
# NVMe that the search service no longer serves: in each layer directory (/mnt/index/l40-2025, l320-2019, ...) it keeps
# the build the service loads (earthgrep_search.index.resolve_build_dir: the `current` link, else the last build by
# name that has a manifest.json) and removes the other finished builds. Every build stays in S3; index-sync can copy one
# back. Half copies without a manifest.json and everything outside the layer directories are left alone.
#   prune-builds.sh [index root, default /mnt/index] [--dry-run]
set -euo pipefail
ROOT=${1:-/mnt/index}
DRY=0
[ "${2:-}" != --dry-run ] || DRY=1
log() { echo "$(date -u +%FT%TZ) [prune-builds] $*"; }
before=$(df --output=avail -B1 "$ROOT" | tail -1)
for layer in "$ROOT"/l[0-9]*-[0-9][0-9][0-9][0-9]; do
  [ -d "$layer" ] || continue
  if [ -e "$layer/current" ]; then
    keep=$(basename "$(readlink -f "$layer/current")")
  else
    keep=$(find "$layer" -mindepth 2 -maxdepth 2 -name manifest.json -printf '%h\n' | xargs -rn1 basename | sort | tail -1)
  fi
  [ -n "$keep" ] || continue
  for b in "$layer"/*/; do
    b=${b%/}
    name=$(basename "$b")
    [ "$name" != "$keep" ] && [ "$name" != current ] && [ -f "$b/manifest.json" ] || continue
    size=$(du -sh "$b" | cut -f1)
    if [ "$DRY" = 1 ]; then log "would remove $b ($size); keeps $keep"; else log "removing $b ($size); keeps $keep"; rm -rf "$b"; fi
  done
done
after=$(df --output=avail -B1 "$ROOT" | tail -1)
log "free on $ROOT: $((before / 1000 ** 3)) GB -> $((after / 1000 ** 3)) GB"
