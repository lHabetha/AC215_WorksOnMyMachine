set -uo pipefail
TS=$(cat ~/c10/bucket-ts)
export C10_V1_BUCKET=gs://earthgrep-dev-layers/cluster10m-$TS
export C10_BUCKET=$C10_V1_BUCKET/study/smoke C10_DATA=/mnt/data/study-smoke C10_CACHE=/mnt/data/cache C10_MIN_OBJECTS=5 C10_E5_QUICK=1
export PYTHONPATH=$HOME/c10:$HOME/repo/src/ingest OPENBLAS_NUM_THREADS=1
ulimit -n $(ulimit -Hn)
PY="nice -n 19 $HOME/repo/experiments/bench-40m/.venv/bin/python"
mkdir -p $C10_DATA/osm
for f in classes.parquet context.parquet osm-summary.json; do [[ -f $C10_DATA/osm/$f ]] || gcloud storage cp $C10_V1_BUCKET/study/osm/$f $C10_DATA/osm/$f; done
run() { echo "== $(date -u +%T) $*"; "$@" > $C10_DATA/smoke-$2.log 2>&1; rc=$?; echo "== $(date -u +%T) rc=$rc"; tail -2 $C10_DATA/smoke-$2.log | cut -c1-400; }
run $PY -m c10.studysmoke --from /mnt/data/c10v2/subset.json --osm $C10_DATA/osm
run $PY -m c10.studyinputs
run $PY -m c10.studylayers --level 20
run $PY -m c10.studylayers --level 40
run $PY -m c10.studyseeds
for lv in 40 20 10; do run $PY -m c10.studyexact --level $lv --workers 8; done
run $PY -m c10.studyeval
run $PY -m c10.studye3 --index k65536
OPENBLAS_NUM_THREADS=1 run $PY -m c10.studye3 --index l40k16384
run $PY -m c10.studye5
run $PY -m c10.studye6
run $PY -m c10.studyreport
echo SMOKE-END
