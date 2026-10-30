#!/bin/bash
# Phase 2 on an App VM (root via SSM): chip CPU breakdown, encodings, Haiku limits and load, end to end.
# Usage: vm-phase2.sh <s3 dir with bench.py> <s3 results dir that holds points.json>
set -euo pipefail
SRC=$1; OUT=$2
W=/tmp/imgbench2; mkdir -p $W; cd $W
export AWS_REGION=${AWS_REGION:-us-west-2}
aws s3 cp --only-show-errors "$SRC/bench.py" bench.py
aws s3 cp --only-show-errors "$OUT/points.json" points.json
CID=$(cd /opt/earthgrep/dev/repo && docker compose -p eg-dev ps -q agents)
[ -n "$CID" ] || { echo "no eg-dev agents container"; exit 1; }
docker cp bench.py "$CID:/tmp/bench.py"; docker cp points.json "$CID:/tmp/points.json"
R=$W/results-phase2.jsonl
B() { docker exec "$CID" python /tmp/bench.py "$@" --points /tmp/points.json 2>>$W/stderr.log | tee -a $R; }
B breakdown --size 400 --conc 8 --n 60 --offset 1400
B breakdown --size 2000 --conc 8 --n 60 --offset 1460
B encode --n 30 --offset 1520
docker exec "$CID" python /tmp/bench.py limits 2>>$W/stderr.log | tee -a $R
B haiku --conc-list 16,32,64 --chips 24 --offset 1550 --key 0
if docker exec "$CID" sh -c 'test -n "$ANTHROPIC_API_KEY_FALLBACK"'; then
  B haiku --conc-list 16 --chips 24 --offset 1550 --key 1
fi
B e2e --chip-conc 8 --llm-conc 16 --n 100 --offset 0
B e2e --chip-conc 8 --llm-conc 16 --n 500 --offset 100
B e2e --chip-conc 32 --llm-conc 32 --read-threads 48 --n 100 --offset 600
B e2e --chip-conc 32 --llm-conc 32 --read-threads 48 --n 500 --offset 700
aws s3 cp --only-show-errors $R "$OUT/results-phase2.jsonl"
tail -c 20000 stderr.log > stderr-tail.log; aws s3 cp --only-show-errors stderr-tail.log "$OUT/stderr-phase2.log"
echo DONE
