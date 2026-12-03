#!/bin/bash
# eg-fetch: copy regions of the Earthgrep index from the data bucket to /data/index on this VM's disk.
#   eg-fetch                      every region in ~ubuntu/earthgrep-regions.txt (one per line), every year, 40 m
#   eg-fetch NL US-MA             these regions
#   EG_YEARS="2017 2025" EG_LEVELS="40 320" eg-fetch NL
#   eg-fetch --list [year]        region names and cell counts of a year's 40 m build (default 2025)
# Per year and level it takes the newest finished build (one with manifest.json) of the first prefix in EG_PREFIXES
# that has one, like the search box (infra/aws/search/sources.env: since Dec 2026 the 2025 layers come from the
# recluster; the old 2025 build in index/ is archived), and copies {REGION}.bin, {REGION}.offsets, centroids.f32 and
# manifest.json to /data/index/l<level>-<year>/<build_id>/.
# aws s3 sync skips files already there, so re-runs (e.g. eg-fetch.service at every boot) take seconds.
set -euo pipefail
set -a; source /etc/earthgrep-research.env; set +a  # EARTHGREP_DATA_BUCKET, AWS_REGION
B="s3://$EARTHGREP_DATA_BUCKET"
PREFIXES=${EG_PREFIXES:-history/recluster/2025-v3/index index}
DEST=/data/index
YEARS=${EG_YEARS:-2017 2018 2019 2020 2021 2022 2023 2024 2025}
LEVELS=${EG_LEVELS:-40}
log() { echo "$(date '+%F %T') $*"; }

newest() {  # newest LAYER: S3 path of the newest finished build of LAYER under the first prefix that has one
  local p b
  for p in $PREFIXES; do
    b=$({ aws s3 ls "$B/$p/$1/" || true; } | awk '{print $2}' | tr -d / | sort -r | while read -r b; do
      aws s3 ls "$B/$p/$1/$b/manifest.json" >/dev/null 2>&1 && { echo "$b"; break; }
    done)
    [[ -n "$b" ]] && { echo "$B/$p/$1/$b"; return 0; }
  done
  return 0  # nothing found: empty output
}

if [[ "${1:-}" == --list ]]; then
  layer="l40-${2:-2025}"
  aws s3 cp --only-show-errors "$(newest "$layer")/manifest.json" - |
    jq -r '.regions | to_entries[] | "\(.key)\t\(.value.cells)"' | sort
  exit 0
fi

if (($#)); then regions=("$@"); else
  mapfile -t regions < <(grep -v '^\s*\(#\|$\)' "$HOME/earthgrep-regions.txt" 2>/dev/null || true)
fi
((${#regions[@]})) || { echo "no regions: eg-fetch NL US-MA, or list them in ~/earthgrep-regions.txt" >&2; exit 1; }

aws configure set default.s3.max_concurrent_requests 32
t0=$(date +%s)
for level in $LEVELS; do
  for year in $YEARS; do
    layer="l$level-$year"
    src=$(newest "$layer")
    [[ -n "$src" ]] || { log "$layer: no finished build, skipped"; continue; }
    build=${src##*/}
    args=(--exclude '*' --include centroids.f32 --include manifest.json)
    for r in "${regions[@]}"; do args+=(--include "$r.bin" --include "$r.offsets"); done
    log "$layer/$build: ${regions[*]}"
    aws s3 sync --only-show-errors "${args[@]}" "$src/" "$DEST/$layer/$build/"
    for r in "${regions[@]}"; do
      [[ -f "$DEST/$layer/$build/$r.bin" ]] || log "  $r: not in $layer (check the name: eg-fetch --list $year)"
    done
  done
done
date '+%F %T' >"$DEST/FETCHED"
log "done in $(($(date +%s) - t0)) s, $(du -sh "$DEST" | cut -f1) in $DEST"
