#!/usr/bin/env bash
# Runs ON the search box, as root, at every boot (index-sync.service) and copies the index from S3 to the NVMe: the
# newest finished build of l40-<current year> and of every l320-<year>, each from the first prefix of
# EARTHGREP_INDEX_PREFIXES (infra/aws/search/sources.env) that has one. Installed to /opt/earthgrep/index-sync.sh by
# vm/deploy-search.sh at every search deploy (the first boot's copy comes from infra/aws/boot/search.sh).
# Hot/cold tiers (docs/hot-cold-tiers.md): of the 40 m layers only the hot countries' region files (.bin) are copied
# (src/common/earthgrep/data/hot_countries.txt); the search service reads the cold ones from S3 on demand. The 320 m
# layers are copied whole (small, and they give the cold regions' extents for polygons).
#   index-sync.sh            remove READY, copy, write READY (boot: the gate answers "loading" meanwhile)
#   index-sync.sh --keep-ready   copy a new build next to the one serving (a switch: docs/hot-cold-tiers.md)
set -euo pipefail
REPO=/opt/earthgrep/search/repo
# shellcheck source=/dev/null
source <(grep -E '^(EARTHGREP_STORE|EARTHGREP_CURRENT_YEAR)=' /opt/earthgrep/.env)
EARTHGREP_INDEX_PREFIXES=index
# shellcheck source=/dev/null
[ ! -f "$REPO/infra/aws/search/sources.env" ] || source <(grep -E '^EARTHGREP_[A-Z_]+=' "$REPO/infra/aws/search/sources.env")
B=${EARTHGREP_STORE%/}
log() { echo "$(date -u +%FT%TZ) [index-sync] $*"; }
/opt/earthgrep/mount-nvme.sh
[ "${1:-}" = --keep-ready ] || rm -f /mnt/index/READY
hot=()
if [ -f "$REPO/src/common/earthgrep/data/hot_countries.txt" ]; then
  mapfile -t hot < <(sed 's/#.*//' "$REPO/src/common/earthgrep/data/hot_countries.txt" | tr -d ' \t\r' |
    grep -E '^[A-Z]{2}$' || true)
fi
only_hot=()   # region files are <CC>.bin or <CC>-<subdivision>.bin; filters later on the line win
if [ "${#hot[@]}" -gt 0 ]; then
  only_hot=(--exclude '[A-Z][A-Z]-*.bin' --exclude '[A-Z][A-Z].bin')
  for c in "${hot[@]}"; do only_hot+=(--include "$c-*.bin" --include "$c.bin"); done
fi
declare -A seen=()
for p in $EARTHGREP_INDEX_PREFIXES; do
  p=${p%/}
  for layer in $(aws s3 ls "$B/$p/" | awk '{print $2}' | tr -d / |
    grep -E "^(l40-$EARTHGREP_CURRENT_YEAR|l320-[0-9]{4})\$" || true); do
    [ -z "${seen[$layer]:-}" ] || continue
    build=$(aws s3 ls "$B/$p/$layer/" | awk '{print $2}' | tr -d / | sort | while read -r b; do
      aws s3 ls "$B/$p/$layer/$b/manifest.json" >/dev/null && echo "$b"; done | tail -1)
    [ -n "$build" ] || { log "$p/$layer: no finished build"; continue; }
    seen[$layer]=1
    case $layer in
      l40-*) skip=("${only_hot[@]}"); what="hot regions only (${#hot[@]} hot countries; the rest stays in S3)" ;;
      *) skip=(); what="all regions" ;;
    esac
    log "sync $p/$layer/$build: $what"
    aws s3 sync --only-show-errors "${skip[@]}" "$B/$p/$layer/$build/" "/mnt/index/$layer/$build/"
  done
done
date -u +%FT%TZ >/mnt/index/READY
log "index ready: $(du -sh /mnt/index | cut -f1)"
