#!/bin/sh
# Everything after the labels exist, in one command.
#   ./run_eval.sh                           final labels: fit and freeze on dev, then report dev, and test ONCE
#   DEV_ONLY=1 ./run_eval.sh <labels>       dev only (test is neither read for tuning nor reported)
# The networks are not trained again: run_models.sh must have written $MA_OUT/{m,a,b,d,e}.jsonl before.
set -eu
cd "$(dirname "$0")"
PY="${PY:-$HOME/earthgrep-work/ml-venv/.venv/bin/python}"
OUT="${MA_OUT:-$HOME/earthgrep-work/ml-work/out}"
DEV_ONLY="${DEV_ONLY:-0}"
LABELS="${1:-$HOME/earthgrep-work/ma-data/labels/final.jsonl}"
if [ "$DEV_ONLY" = 1 ]; then RES="${MA_RES:-results/prelim_dev}"; else RES="${MA_RES:-results/final}"; fi
[ -s "$LABELS" ] || { echo "no labels at $LABELS"; exit 1; }
[ -e "$RES/results_test.json" ] && { echo "$RES/results_test.json exists: test was already reported"; exit 1; }
for m in m a b d e; do [ -s "$OUT/$m.jsonl" ] || { echo "missing $OUT/$m.jsonl"; exit 1; }; done
mkdir -p "$RES"
"$PY" fuse.py "$LABELS" "$OUT/fused.jsonl" "M=$OUT/m.jsonl" "A=$OUT/a.jsonl" "B=$OUT/b.jsonl" "E=$OUT/e.jsonl"
set -- "M=$OUT/m.jsonl" "A=$OUT/a.jsonl" "B=$OUT/b.jsonl" "D=$OUT/d.jsonl" "E=$OUT/e.jsonl" "fused=$OUT/fused.jsonl"
"$PY" evaluate.py tune "$LABELS" "$RES/frozen.json" "$@" >/dev/null
"$PY" evaluate.py devreport "$LABELS" "$RES/frozen.json" "$RES/results_dev.json" "$@" >/dev/null
"$PY" evaluate.py md "$RES/results_dev.json" "$RES/results_dev.md"
if [ "$DEV_ONLY" != 1 ]; then
  "$PY" evaluate.py test "$LABELS" "$RES/frozen.json" "$RES/results_test.json" "$@" >/dev/null
  "$PY" evaluate.py md "$RES/results_test.json" "$RES/results_test.md"
fi
echo "done: $RES"
