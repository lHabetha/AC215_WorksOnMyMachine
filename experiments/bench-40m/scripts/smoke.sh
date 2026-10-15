#!/usr/bin/env bash
# Smoke run on the few tiles of a layer that hold the most seeds (bench40m.layersel), each step fed with the run
# ids of the steps before it: exact -> baseline -> simulate --project -> sweep -> clusters train / assign -> fsweep
# (not covered:
# pca, a full simulate pass, --basis-level 20).
# Small sizes everywhere (top 20k, k = 64), so it checks wiring, run pairing and level handling, not speed.
# Smoke runs keep their own work directories (layersel.subset_tag), never those of full-layer runs.
#   scripts/smoke.sh --level 20 [--data-dir /mnt/data] [--n-tiles 3] [--seeds seeds/seeds-v2.json]
set -euo pipefail
shopt -s inherit_errexit  # a failing CLI inside $(step ...) stops the script at once

LEVEL=40
DATA=/mnt/data
N=3
SEEDS=seeds/seeds-v2.json
while [[ $# -gt 0 ]]; do
  case $1 in
    --level) LEVEL=$2; shift 2 ;;
    --data-dir) DATA=$2; shift 2 ;;
    --n-tiles) N=$2; shift 2 ;;
    --seeds) SEEDS=$2; shift 2 ;;
    *) echo "usage: $0 [--level 40] [--data-dir DIR] [--n-tiles 3] [--seeds FILE]" >&2; exit 2 ;;
  esac
done
cd "$(dirname "$0")/.."
export EARTHGREP_DATA_DIR=$DATA

# Each CLI prints one JSON line with its run_id last on stdout (logs go to stderr).
step() {
  local name=$1
  shift
  echo "== $name: $*" >&2
  local out
  out=$(uv run python -m "$@")
  echo "$out" >&2
  tail -n 1 <<<"$out" | python3 -c 'import json, sys; print(json.loads(sys.stdin.read())["run_id"])'
}

line=$(uv run python -m bench40m.layersel --seeds "$SEEDS" --level "$LEVEL" --n "$N" --data-dir "$DATA")
read -ra tiles <<<"$line"
(( ${#tiles[@]} )) || { echo "no tile of l$LEVEL holds a seed of $SEEDS" >&2; exit 1; }
common=(--data-dir "$DATA" --level "$LEVEL" --tiles "${tiles[@]}")
echo "level $LEVEL, tiles ${tiles[*]}" >&2

ex=$(step exact bench40m.exact --seeds "$SEEDS" --top-n 20000 --workers "$N" "${common[@]}")
bl=$(step baseline bench40m.baseline --exact-run "$ex" --threads 4 "${common[@]}")
sim=$(step simulate bench40m.simulate --exact-run "$ex" --workers "$N" --project 1 "${common[@]}")
sw=$(step sweep bench40m.sweep --variant pca32-b4 --exact-run "$ex" --sim-run "$sim" --shards 4 "${common[@]}")
tr=$(step clusters-train bench40m.clusters train --k 64 --sample 200000 --niter 4 "${common[@]}")
as=$(step clusters-assign bench40m.clusters assign --train-run "$tr" --k 64 --ef-search 32 "${common[@]}")
fs=$(step fsweep bench40m.fsweep --k 64 --train-run "$tr" --variant pca32-b4 --m 1 --exact-run "$ex" \
  --sim-run "$sim" --nprobe 1 2 4 "${common[@]}")
echo "smoke ok at l$LEVEL: exact $ex baseline $bl simulate $sim sweep $sw train $tr assign $as fsweep $fs"
