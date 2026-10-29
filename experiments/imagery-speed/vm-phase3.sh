#!/bin/bash
# Phase 3 on an App VM (root via SSM): JPEG instead of PNG chips, same points as the PNG baseline.
# Usage: vm-phase3.sh <s3 dir with bench.py> <s3 results dir that holds points.json>
set -euo pipefail
SRC=$1; OUT=$2
W=/tmp/imgbench3; mkdir -p $W; cd $W
export AWS_REGION=${AWS_REGION:-us-west-2}
aws s3 cp --only-show-errors "$SRC/bench.py" bench.py
aws s3 cp --only-show-errors "$OUT/points.json" points.json
CID=$(cd /opt/earthgrep/dev/repo && docker compose -p eg-dev ps -q agents)
[ -n "$CID" ] || { echo "no eg-dev agents container"; exit 1; }
docker cp bench.py "$CID:/tmp/bench.py"; docker cp points.json "$CID:/tmp/points.json"
R=$W/results-phase3.jsonl
B() { docker exec "$CID" python /tmp/bench.py "$@" --points /tmp/points.json 2>>$W/stderr.log | tee -a $R; }
for size in 400 2000; do for conc in 8 32; do
  B chips --source naip --size $size --conc $conc --n 100 --offset 0 --jpeg 85
  B chips --source naip --size $size --conc $conc --n 100 --offset 0
done; done
B breakdown --size 400 --conc 8 --n 60 --offset 1400 --jpeg 85
B e2e --chip-conc 8 --llm-conc 16 --n 500 --offset 100 --jpeg 85
B e2e --chip-conc 32 --llm-conc 32 --read-threads 48 --n 500 --offset 100 --jpeg 85
B e2e --chip-conc 32 --llm-conc 32 --read-threads 48 --n 500 --offset 100
B e2e --chip-conc 16 --llm-conc 16 --read-threads 32 --n 500 --offset 100 --jpeg 85
B e2e --chip-conc 16 --llm-conc 16 --read-threads 32 --n 100 --offset 600 --jpeg 85
aws s3 cp --only-show-errors $R "$OUT/results-phase3.jsonl"
tail -c 20000 stderr.log > stderr-tail.log; aws s3 cp --only-show-errors stderr-tail.log "$OUT/stderr-phase3.log"
echo DONE
