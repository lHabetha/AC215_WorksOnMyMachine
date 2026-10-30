#!/bin/bash
# Runs on an App VM (as root via SSM): the chip matrix inside the dev stack's agents container.
# Usage: vm-chips.sh <s3 dir with bench.py [+ aws-map.json]> <s3 results dir> <phase: azure|aws>
set -euo pipefail
SRC=$1; OUT=$2; PHASE=$3
W=/tmp/imgbench; mkdir -p $W; cd $W
export AWS_REGION=${AWS_REGION:-us-west-2}
aws s3 cp --only-show-errors "$SRC/bench.py" bench.py
CID=$(cd /opt/earthgrep/dev/repo && docker compose -p eg-dev ps -q agents)
[ -n "$CID" ] || { echo "no eg-dev agents container"; exit 1; }
docker cp bench.py "$CID:/tmp/bench.py"
B() { docker exec "$CID" python /tmp/bench.py "$@" 2>>$W/stderr.log | tee -a $W/results-$PHASE.jsonl; }
if [ "$PHASE" = azure ]; then
  docker exec "$CID" python /tmp/bench.py points --n 1800 --seed 1 > points.json 2>>$W/stderr.log
  docker cp points.json "$CID:/tmp/points.json"
  aws s3 cp --only-show-errors points.json "$OUT/points.json"
  off=0
  for size in 400 2000; do for conc in 8 16 32; do
    B chips --source naip --size $size --conc $conc --n 100 --offset $off --points /tmp/points.json; off=$((off+100))
  done; done
  for size in 400 2000; do for conc in 8 16 32; do
    B chips --source sentinel2 --size $size --conc $conc --n 100 --offset $off --points /tmp/points.json; off=$((off+100))
  done; done
  for size in 400 2000; do
    B chips --source naip --size $size --conc 32 --read-threads 48 --n 100 --offset $off --points /tmp/points.json; off=$((off+100))
  done
  o=0
  for size in 400 2000; do for conc in 8 16 32; do
    B chips --source de_by --size $size --conc $conc --n 100 --offset $o; o=$((o+100))
  done; done
  for size in 400 2000; do
    B chips --source de_by --size $size --conc 32 --ortho-conc 32 --n 100 --offset $o; o=$((o+100))
  done
else
  aws s3 cp --only-show-errors "$SRC/aws-map.json" aws-map.json
  aws s3 cp --only-show-errors "$OUT/points.json" points.json
  docker cp points.json "$CID:/tmp/points.json"; docker cp aws-map.json "$CID:/tmp/aws-map.json"
  off=0
  for size in 400 2000; do for conc in 8 16 32; do
    B chips --source naip --size $size --conc $conc --n 100 --offset $off --points /tmp/points.json --href-map /tmp/aws-map.json; off=$((off+100))
  done; done
  for size in 400 2000; do
    B chips --source naip --size $size --conc 32 --read-threads 48 --n 100 --offset $off --points /tmp/points.json --href-map /tmp/aws-map.json; off=$((off+100))
  done
fi
aws s3 cp --only-show-errors results-$PHASE.jsonl "$OUT/results-$PHASE.jsonl"
tail -c 20000 stderr.log > stderr-tail.log; aws s3 cp --only-show-errors stderr-tail.log "$OUT/stderr-$PHASE.log"
echo DONE
