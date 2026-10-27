#!/bin/bash
# The aws-320m test chain (README.md). Runs as ubuntu under systemd (unit eg-run). Every step leaves a done-marker,
# so re-running skips finished steps; results/ is copied to S3 after each step and every 5 minutes.
# Ends with `sudo shutdown -h now` (= terminate) unless KEEP=1 is set in the environment.
set -uo pipefail

N=/mnt/nvme
R=$N/results
REPO=$N/repo
UV=$HOME/.local/bin/uv
S3="s3://$BUCKET/aws-320m/$RUN"
EXP=$REPO/experiments/aws-320m
T=$(nproc)
W=$(( T*8>128 ? 128 : (T*8>32 ? T*8 : 32) ))  # tile reader processes (I/O bound)
# At 40 m one tile holds ~1.3 GB while decoded: 32 readers on 32 GB RAM were OOM-killed (26 Oct), so ~3 GB per reader.
MEMGB=$(free -g | awk '/^Mem:/{print $2}')
W40=$(( MEMGB/3 > 128 ? 128 : (MEMGB/3 < 2 ? 2 : MEMGB/3) ))
MB=$(( MEMGB*3/4 ))
mkdir -p $R/done
exec >> $R/run.log 2>&1

export EARTHGREP_SOURCECOOP_BASE="https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/"
export EARTHGREP_GIT_SHA="$(cat $REPO/experiments/aws-320m/GIT_SHA 2>/dev/null || echo unknown)"
export EARTHGREP_ALLOW_NO_TOKEN=1
B320="aef-v1-2024-l320-k4096-$RUN"
B40="aef-v1-2024-l40-k4096-3states-$RUN"

log() { echo "$(date -u +%FT%TZ) $*"; }
sync_up() { aws s3 sync --only-show-errors $R "$S3/results/"; }
( while sleep 300; do sync_up; done ) &
SYNCER=$!
sar -o $R/sar.bin 30 >/dev/null 2>&1 &   # CPU, memory, disk, network every 30 s for the whole run
SAR=$!

step() {  # step NAME CMD...: run once, time it, record exit code, sync
  local name=$1; shift
  if [[ -f $R/done/$name ]]; then log "skip $name (done)"; return 0; fi
  log "start $name"
  local t0=$(date +%s)
  ( cd $REPO && "$@" ) > $R/$name.out 2>&1
  local rc=$?
  echo "{\"step\":\"$name\",\"rc\":$rc,\"seconds\":$(( $(date +%s) - t0 ))}" >> $R/steps.jsonl
  log "end $name rc=$rc after $(( $(date +%s) - t0 )) s"
  [[ $rc == 0 ]] && touch $R/done/$name
  sync_up
  return $rc
}

serve() {  # serve PORT INDEX_DIR LAYER: start the search service in the background, wait until it answers
  EARTHGREP_INDEX_DIR=$2 EARTHGREP_LAYER=$3 EARTHGREP_DATA_DIR=$N/data \
    $UV --directory $REPO run uvicorn earthgrep_search.app:app --host 127.0.0.1 --port $1 > $R/serve-$1.log 2>&1 &
  echo $! > $R/serve-$1.pid
  for _ in $(seq 120); do curl -sf http://127.0.0.1:$1/health >/dev/null && return 0; sleep 2; done
  log "service on $1 did not come up"; return 1
}
unserve() { kill "$(cat $R/serve-$1.pid)" 2>/dev/null; sleep 3; }

{ nproc; free -g; df -h $N; lsblk; uname -a; } > $R/machine.txt 2>&1
log "run $RUN start"

# 1. Disk and read baseline: NVMe throughput (fio), mirror reads via CDN vs the bucket in-region.
step fio bash -c "cd $N && fio --name=seq --rw=read --bs=1M --size=8G --numjobs=4 --iodepth=32 --ioengine=libaio \
  --direct=1 --group_reporting --output-format=json > $R/fio-seq.json && \
  fio --name=rand --rw=randread --bs=256k --size=8G --numjobs=4 --iodepth=32 --ioengine=libaio --direct=1 \
  --group_reporting --output-format=json > $R/fio-rand.json && rm -f $N/seq.* $N/rand.*"
step readprobe $UV run python -u $EXP/vm/read_probe.py --out $R/readprobe.jsonl --cache-dir $N/cache

# 2. The 320 m US index: 4,096 global clusters, one shard per state.
step build320 $UV run python -u -m earthgrep_index.clusters build --build-id $B320 --store $N/store320 \
  --scratch $N/work320 --cache-dir $N/cache --year 2024 --level 320 --k 4096 --source sourcecoop --regions all \
  --sample-frac 0.25 --workers $W --threads $T --mem-budget-gb $MB --recall-regions US-RI US-MA US-CO US-TX
step verify320 $UV run python -u -m earthgrep_index.clusters verify --build-id $B320 --store $N/store320 \
  --scratch $N/work320 --cache-dir $N/cache --year 2024 --level 320 --k 4096 --source sourcecoop \
  --recall-regions US-RI US-MA US-CO US-TX --threads $T
step recall320 bash -c "export EARTHGREP_INDEX_DIR=$N/store320/index EARTHGREP_LAYER=l320-2024; \
  for f in 0.001 0.004 0.02; do $UV run python -u -m earthgrep_search.bench recall --regions US-RI US-MA US-CT US-CO US-TX US \
  --queries 20 --scan-fraction \$f --min-cells 0; done; \
  $UV run python -u -m earthgrep_search.bench recall --regions US-RI US-MA US-CT US-CO US-TX US --queries 20"

# 3. Load test over HTTP on the 320 m index (cold and warm, concurrency up to the breaking point).
if [[ ! -f $R/done/load320 ]]; then
  serve 9201 $N/store320/index l320-2024 && \
    step load320 $UV run python -u $EXP/vm/load_bench.py --url http://127.0.0.1:9201 \
      --index-dir $N/store320/index --layer l320-2024 --out $R/load320.jsonl
  unserve 9201
fi

# 4. Real 40 m for three states (read speed at 40 m, recall at 40 m with k = 4,096).
step real40 $UV run python -u -m earthgrep_index.clusters build --build-id $B40 --store $N/store40 \
  --scratch $N/work40 --cache-dir $N/cache --year 2024 --level 40 --k 4096 --source sourcecoop \
  --regions US-RI US-MA US-CO --sample-frac 0.25 --workers $W40 --threads $T --mem-budget-gb $MB \
  --recall-regions US-RI US-MA US-CO
step recall40 bash -c "export EARTHGREP_INDEX_DIR=$N/store40/index EARTHGREP_LAYER=l40-2024; \
  $UV run python -u -m earthgrep_search.bench recall --regions US-RI US-MA US-CO --queries 20"

# 5. Synthetic full-size 40 m CONUS index (64 x the 320 m rows, ~385 GB) and the same load test on it.
step synth40 $UV run python -u $EXP/vm/synth40.py --src $N/store320/index/l320-2024/$B320 \
  --dst $N/synth/index/l40-2024/synth40-$RUN
if [[ ! -f $R/done/load40 ]]; then
  serve 9202 $N/synth/index l40-2024 && \
    step load40 $UV run python -u $EXP/vm/load_bench.py --url http://127.0.0.1:9202 \
      --index-dir $N/synth/index --layer l40-2024 --out $R/load40.jsonl --exact-us
  unserve 9202
fi

# 6. "World" size: as if US + Canada + South America + Europe at 40 m (~1.8 TB, factor 300 over the 320 m US cells)
#    were one index; the synthetic CONUS copy is removed first to make room. A query over all of it scans 0.4 %.
if [[ ! -f $R/done/loadW ]]; then
  rm -rf $N/synth
  step synthW $UV run python -u $EXP/vm/synth40.py --src $N/store320/index/l320-2024/$B320 \
    --dst $N/synthW/index/l40-2024/synthW-$RUN --factor 300 && \
  serve 9203 $N/synthW/index l40-2024 && \
    step loadW $UV run python -u $EXP/vm/load_bench.py --url http://127.0.0.1:9203 \
      --index-dir $N/synthW/index --layer l40-2024 --out $R/loadW.jsonl --regions US-TX US --levels 1 4 16 64
  unserve 9203
fi

log "run $RUN finished"
kill $SAR $SYNCER 2>/dev/null
sadf -j $R/sar.bin -- -u -r -d -n DEV > $R/sar.json 2>/dev/null
cp /var/log/eg-bootstrap.log $R/ 2>/dev/null
sync_up
[[ "${KEEP:-0}" == 1 ]] || sudo shutdown -h +5 "aws-320m finished"
