#!/bin/sh
# Train and run every method, in one command:  ./run_models.sh
# Needs the view folder (common.VIEWS) and the weights in $MA_WORK/weights (see README.md). About one hour on an M5 Pro.
set -eu
cd "$(dirname "$0")"
PY="${PY:-$HOME/earthgrep-work/ml-venv/.venv/bin/python}"
OUT="${MA_OUT:-$HOME/earthgrep-work/ml-work/out}"
mkdir -p "$OUT"
"$PY" sun.py 250
"$PY" m_record.py "$OUT/m.jsonl"
"$PY" b_seg.py cache
"$PY" a_classic.py "$OUT/a.jsonl" --workers 5 > "$OUT/a.log" 2>&1 &
for fold in 0 1; do "$PY" b_seg.py train "$fold" --epochs "${B_EPOCHS:-6}"; done
"$PY" b_seg.py predict
"$PY" b_change.py "$OUT/b.jsonl"
"$PY" d_pool.py weak
for fold in 0 1; do "$PY" d_pool.py train "$fold" --round 1 --epochs 3; done
"$PY" d_pool.py predict --round 1
"$PY" d_pool.py change "$OUT/d_round1.jsonl"
cp "$OUT/d_round1.jsonl" "$OUT/d.jsonl"   # D stops here: round 1 failed on real pools (README)
# E learns from dev labels (cross-fitted). The reported weights used labels/prelim_dev.jsonl.
LABELS="${LABELS:-$HOME/earthgrep-work/ma-data/labels/prelim_dev.jsonl}"
for fold in 0 1; do "$PY" e_pair.py train "$fold" --labels "$LABELS"; done
"$PY" e_pair.py predict
"$PY" e_pair.py change "$OUT/e.jsonl"
wait
cat "$OUT/a.log"
