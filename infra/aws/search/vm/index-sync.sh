#!/usr/bin/env bash
# Runs ON the search box, as root, at every boot (index-sync.service) and copies the index from S3 to the NVMe: the
# newest finished build of l40-<current year> and of every l320-<year>, each from the first prefix of
# EARTHGREP_INDEX_PREFIXES (infra/aws/search/sources.env) that has one. Installed to /opt/earthgrep/index-sync.sh by
# vm/deploy-search.sh at every search deploy (the first boot's copy comes from infra/aws/boot/search.sh).
# Hot/cold tiers (docs/hot-cold-tiers.md): of the 40 m layers only the hot countries' region files (.bin) are copied
# (src/common/earthgrep/data/hot_countries.txt); the search service reads the cold ones from S3 on demand. The 320 m
# layers are copied whole (small, and they give the cold regions' extents for polygons).
# Supplement builds (a prefix such as history/recluster/supp/index after the layer's own one): a later prefix's build
# of a layer with the same centroids adds the regions the first build lacks; its files go into the first build's
# directory and its regions into that manifest.json (the search service does the same for layers read from S3).
#   index-sync.sh            remove READY, copy, write READY (boot: the gate answers "loading" meanwhile)
#   index-sync.sh --keep-ready   copy a new build next to the one serving (a switch: docs/hot-cold-tiers.md)
set -euo pipefail
REPO=/opt/earthgrep/search/repo
# shellcheck source=/dev/null
source <(grep -E '^(EARTHGREP_STORE|EARTHGREP_CURRENT_YEAR)=' /opt/earthgrep/.env)
EARTHGREP_INDEX_PREFIXES=index
# KEY=VALUE lines read as text: a value may hold spaces (EARTHGREP_INDEX_PREFIXES), and `source` would run its second
# word as a command (27 Nov 2026: "index: command not found" stopped the switch before it began)
if [ -f "$REPO/infra/aws/search/sources.env" ]; then
  while IFS='=' read -r k v; do printf -v "$k" '%s' "$v"; done < <(grep -E '^EARTHGREP_[A-Z0-9_]+=' "$REPO/infra/aws/search/sources.env")
fi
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
newest() {   # newest PREFIX LAYER: the newest build id under PREFIX/LAYER/ that has a manifest.json
  aws s3 ls "$B/$1/$2/" | awk '{print $2}' | tr -d / | sort | while read -r b; do
    aws s3 ls "$B/$1/$2/$b/manifest.json" >/dev/null && echo "$b"; done | tail -1
}
join_manifest() {   # join_manifest DIR SUPP_MANIFEST: add the regions DIR lacks (prints their names); first one wins
  python3 - "$1/manifest.json" "$2" <<'PY'
import json, sys
dst, sup = (json.load(open(f)) for f in sys.argv[1:3])
listed, slisted = dst["regions"], sup["regions"]
regions = dict(listed) if isinstance(listed, dict) else {r: {} for r in listed}
smeta = slisted if isinstance(slisted, dict) else {r: {} for r in slisted}
add = [r for r in smeta if r not in regions]
served = dst.get("served_regions") or [r for r in regions if r != "US-NONE"]
sserved = sup.get("served_regions") or [r for r in smeta if r != "US-NONE"]
regions |= {r: smeta[r] for r in add}
dst["regions"] = regions if isinstance(listed, dict) else list(regions)
dst["served_regions"] = served + [r for r in sserved if r in add]
dst.setdefault("joined", []).append({"build_id": sup.get("build_id"), "regions": add})
json.dump(dst, open(sys.argv[1] + ".tmp", "w"))
print(" ".join(add))
PY
}
sha_of() { python3 -c 'import json,sys; print((json.load(open(sys.argv[1])).get("sha256") or {}).get("centroids.f32",""))' "$1"; }
# Each layer: its own build from the first prefix that has one; the later prefixes' builds of the same layer with the
# same centroids (the recluster's supplement builds: the new countries' older years) add the regions it lacks.
declare -A first=() extra=()
for p in $EARTHGREP_INDEX_PREFIXES; do
  p=${p%/}
  for layer in $(aws s3 ls "$B/$p/" | awk '{print $2}' | tr -d / |
    grep -E "^(l40-$EARTHGREP_CURRENT_YEAR|l320-[0-9]{4})\$" || true); do
    build=$(newest "$p" "$layer")
    [ -n "$build" ] || { log "$p/$layer: no finished build"; continue; }
    if [ -z "${first[$layer]:-}" ]; then first[$layer]="$p/$layer/$build"; else extra[$layer]+=" $p/$layer/$build"; fi
  done
done
for layer in "${!first[@]}"; do
  key=${first[$layer]}
  build=${key##*/}
  dst=/mnt/index/$layer/$build
  case $layer in
    l40-*) skip=("${only_hot[@]}"); what="hot regions only (${#hot[@]} hot countries; the rest stays in S3)" ;;
    *) skip=(); what="all regions" ;;
  esac
  log "sync $key: $what"
  aws s3 sync --only-show-errors "${skip[@]}" "$B/$key/" "$dst/"
  for k in ${extra[$layer]:-}; do
    tmp=$(mktemp -d)
    aws s3 cp --quiet "$B/$k/manifest.json" "$tmp/manifest.json"
    a=$(sha_of "$dst/manifest.json") b=$(sha_of "$tmp/manifest.json")
    if [ -z "$a" ] || [ -z "$b" ]; then   # no sha in a manifest: compare the files
      aws s3 cp --quiet "$B/$k/centroids.f32" "$tmp/centroids.f32"
      cmp -s "$tmp/centroids.f32" "$dst/centroids.f32" && a=same b=same || { a=x b=y; }
    fi
    if [ "$a" != "$b" ]; then
      log "skip $k: other centroids than $key"
      rm -rf "$tmp"
      continue
    fi
    add=$(join_manifest "$dst" "$tmp/manifest.json")
    if [ -n "$add" ]; then
      inc=()
      for r in $add; do inc+=(--include "$r.bin" --include "$r.offsets"); done
      if [ "${skip[*]:-}" != "" ]; then   # l40: a cold region's .offsets yes, its .bin stays in S3
        inc=()
        for r in $add; do
          inc+=(--include "$r.offsets")
          case " ${hot[*]} " in *" ${r:0:2} "*) inc+=(--include "$r.bin") ;; esac
        done
      fi
      log "join $k: $(wc -w <<<"$add") regions"
      aws s3 sync --only-show-errors --exclude '*' "${inc[@]}" "$B/$k/" "$dst/"
    fi
    mv "$dst/manifest.json.tmp" "$dst/manifest.json"   # last: the manifest lists only files that are there
    rm -rf "$tmp"
  done
done
date -u +%FT%TZ >/mnt/index/READY
log "index ready: $(du -sh /mnt/index | cut -f1)"
