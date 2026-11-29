#!/bin/sh
# Everything after the labels exist, in one command:  ./run_eval.sh [labels.jsonl]
# 1. fit the calibrated and fused scores on dev, 2. freeze the thresholds on dev, 3. report dev and test.
# The test report is written once: the script stops when results_test.json already exists.
set -eu
cd "$(dirname "$0")"
PY="${PY:-$HOME/earthgrep-work/ml-venv/.venv/bin/python}"
OUT="${MA_OUT:-$HOME/earthgrep-work/ml-work/out}"
RES="${MA_RES:-results}"
LABELS="${1:-$HOME/earthgrep-work/ma-data/labels/final.jsonl}"
mkdir -p "$RES"
[ -e "$RES/results_test.json" ] && { echo "$RES/results_test.json exists: test was already reported"; exit 1; }
M="M=$OUT/m.jsonl"; A="A=$OUT/a.jsonl"; B="B=$OUT/b.jsonl"; C="C=$OUT/c.jsonl"; D="D=$OUT/d.jsonl"
"$PY" fuse.py "$LABELS" "$OUT/a_cal.jsonl" "$A"
"$PY" fuse.py "$LABELS" "$OUT/b_cal.jsonl" "$B"
"$PY" fuse.py "$LABELS" "$OUT/c_cal.jsonl" "$C"
"$PY" fuse.py "$LABELS" "$OUT/fused.jsonl" "$A" "$B" "$C" "$D"
"$PY" fuse.py "$LABELS" "$OUT/fused_m.jsonl" "$A" "$B" "$C" "$D" "$M"
set -- "$M" "$A" "A-cal=$OUT/a_cal.jsonl" "$B" "B-cal=$OUT/b_cal.jsonl" "C0=$OUT/c0.jsonl" "$C" \
  "C-cal=$OUT/c_cal.jsonl" "$D" "fused=$OUT/fused.jsonl" "fused+M=$OUT/fused_m.jsonl"
"$PY" evaluate.py tune "$LABELS" "$RES/frozen.json" "$@" >/dev/null
"$PY" evaluate.py devreport "$LABELS" "$RES/frozen.json" "$RES/results_dev.json" "$@" >/dev/null
"$PY" evaluate.py md "$RES/results_dev.json" "$RES/results_dev.md"
if [ "${DEV_ONLY:-0}" = 0 ]; then
  "$PY" evaluate.py test "$LABELS" "$RES/frozen.json" "$RES/results_test.json" "$@" >/dev/null
  "$PY" evaluate.py md "$RES/results_test.json" "$RES/results_test.md"
fi
echo "done: $RES"
