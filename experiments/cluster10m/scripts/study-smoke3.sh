set -uo pipefail
TS=$(cat ~/c10/bucket-ts)
export C10_V1_BUCKET=gs://earthgrep-dev-layers/cluster10m-$TS
export C10_BUCKET=$C10_V1_BUCKET/study/smoke C10_DATA=/mnt/data/study-smoke C10_CACHE=/mnt/data/cache C10_MIN_OBJECTS=5 C10_E5_QUICK=1
export PYTHONPATH=$HOME/c10:$HOME/repo/src/ingest OPENBLAS_NUM_THREADS=1
ulimit -n $(ulimit -Hn)
PY="nice -n 19 $HOME/repo/experiments/bench-40m/.venv/bin/python"
n=0
run() { n=$((n+1)); echo "== $(date -u +%T) $*"; "$@" > $C10_DATA/smoke2-$n.log 2>&1; rc=$?; echo "== $(date -u +%T) rc=$rc"; tail -4 $C10_DATA/smoke2-$n.log | cut -c1-400; }
for lv in 40 20 10; do run $PY -m c10.studyexact --level $lv --workers 8 --test-only; done
run $PY -m c10.studyeval
run $PY -m c10.studye3 --index k65536
run $PY -m c10.studye3 --index l40k16384
run $PY -m c10.studyreport
echo SMOKE-END
