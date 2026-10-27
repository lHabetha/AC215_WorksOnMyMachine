#!/bin/bash
# One-time data build (doc "Earthgrep data build: regions and run", approved by Linus 26 Oct 2026): for each year
# 2017-2025, the 40 m (k = 65,536) and 320 m (k = 4,096) cluster index of the americas-europe regions, written to
# s3://$BUCKET/$WBNAME/index/<layer>/<build_id>/. Several boxes can run this at once: a box claims a (year, level) with a
# conditional S3 write (put-object --if-none-match), so no unit is built twice. Each unit builds on local NVMe, is
# lightly verified, synced to S3, marked done, and its local files are deleted. Runs as ubuntu under systemd.
set -uo pipefail

N=/mnt/nvme
R=$N/results
REPO=$N/repo
UV=$HOME/.local/bin/uv
S3RUN="s3://$BUCKET/aws-320m/$RUN"
WB="s3://$BUCKET/${WBNAME:-worldbuild}"   # claims/, done/ and regions.parquet live here
mkdir -p $R
exec >> $R/run.log 2>&1
log() { echo "$(date -u +%FT%TZ) $*"; }

export EARTHGREP_SOURCECOOP_BASE="https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/"
export EARTHGREP_GIT_SHA="$(cat $REPO/experiments/aws-320m/GIT_SHA 2>/dev/null || echo unknown)"
aws configure set default.s3.preferred_transfer_client crt
aws configure set default.s3.target_bandwidth 50Gb/s
T=$(nproc)
MEMGB=$(free -g | awk '/^Mem:/{print $2}')
W40=$(( MEMGB/3 > 128 ? 128 : MEMGB/3 ))   # 40 m readers: ~1.3 GB each while decoding, 3 GB of headroom
MB=$(( MEMGB*6/10 ))                       # shard memory budget
ID=$(cat /var/lib/cloud/data/instance-id 2>/dev/null || hostname)
[[ -z "${YEARS:-}" ]] && YEARS="2024 2025 2023 2022 2021 2020 2019 2018 2017"
REGIONS=$N/regions/regions.parquet
mkdir -p $N/regions
aws s3 cp --only-show-errors "$WB/regions.parquet" $REGIONS

sync_up() { aws s3 sync --only-show-errors $R "$S3RUN/results/"; }
( while sleep 300; do sync_up; done ) &
sar -o $R/sar.bin 60 >/dev/null 2>&1 &
{ nproc; free -g; df -h $N; lsblk; } > $R/machine.txt 2>&1
log "worldbuild start on $ID: $T CPUs, $MEMGB GB RAM, years $YEARS"

claim() {  # claim UNIT: true if this box owns it now (first writer wins) or already did (restart after a fix)
  local key="${WBNAME:-worldbuild}/claims/$1"
  echo "$ID $(date -u +%FT%TZ)" > $N/claim.txt
  aws s3api put-object --bucket "$BUCKET" --key "$key" --body $N/claim.txt --if-none-match '*' >/dev/null 2>&1 \
    || aws s3 cp --only-show-errors "s3://$BUCKET/$key" - 2>/dev/null | grep -q "^$ID "
}

unit() {  # unit YEAR LEVEL K SAMPLE_FRAC WORKERS
  local y=$1 lv=$2 k=$3 frac=$4 w=$5
  local u="$y-l$lv" bid="aef-v1-$y-l$lv-k$k-ae-$RUN"
  aws s3 ls "$WB/done/$u" >/dev/null 2>&1 && { log "skip $u (done elsewhere)"; return 0; }
  claim "$u" || { log "skip $u (claimed by another box)"; return 0; }
  log "start $u ($bid)"
  local t0=$(date +%s)
  ( cd $REPO && $UV run python -u -m earthgrep_index.clusters build --build-id $bid --store $N/store \
      --scratch $N/work --cache-dir $N/cache --year $y --level $lv --k $k --source sourcecoop \
      --regions served --regions-file $REGIONS --sample-frac $frac --sample-size 20000000 \
      --workers $w --threads $T --shard-workers 16 --mem-budget-gb $MB ) > $R/build-$u.out 2>&1 \
    || { log "FAILED build $u"; return 1; }
  ( cd $REPO && $UV run python -u -m earthgrep_index.clusters verify --build-id $bid --store $N/store \
      --scratch $N/work --cache-dir $N/cache --year $y --level $lv --k $k --source sourcecoop \
      --regions served --regions-file $REGIONS --recall-regions US-RI NL UY-MO --queries 5 --conus-queries 0 \
      --source-cells 20 --threads $T ) > $R/verify-$u.out 2>&1 || log "verify $u failed (build kept)"
  cp $N/store/tmp-build/$bid/verify.json $R/verify-$u.json 2>/dev/null
  aws s3 sync --only-show-errors $N/store/index/l$lv-$y/$bid/ "$WB/index/l$lv-$y/$bid/" \
    || { log "FAILED upload $u"; return 1; }
  aws s3 sync --only-show-errors $N/store/tmp-build/$bid/steps/ "$WB/index/l$lv-$y/$bid/build-steps/"
  echo "$bid $(date -u +%FT%TZ) $ID" | aws s3 cp - "$WB/done/$u"
  rm -rf $N/store/tmp-build/$bid $N/store/index/l$lv-$y/$bid $N/work/$bid
  log "end $u after $(( $(date +%s) - t0 )) s"
  sync_up
}

for y in $YEARS; do
  unit $y 40 65536 0.002 $W40
  unit $y 320 4096 0.25 $(( T*8 > 128 ? 128 : T*8 ))
done
log "worldbuild finished on $ID"
sadf -j $R/sar.bin -- -u -r -d -n DEV > $R/sar.json 2>/dev/null
cp /var/log/eg-bootstrap.log $R/ 2>/dev/null
sync_up
[[ "${KEEP:-0}" == 1 ]] || sudo shutdown -h +2 "worldbuild finished"
