#!/bin/bash
# EC2 user data of the recluster index VM (10-index.sh fills @PREFIX@, @HOURS@, @YEAR@, @COMMIT@). Runs once as root:
# watchdog, NVMe RAID0, code from S3, uv env, regions file, then the 40 m (k = 65,536) and 320 m (k = 4,096) cluster
# index of all served regions for one year, straight from the public AEF COGs (Source Cooperative, same region),
# exactly as experiments/aws-320m/vm/worldbuild.sh built the live one. Each layer is verified, then uploaded to
# @PREFIX@/index/l<level>-<year>/<build_id>/. out/ goes to S3 every 2 minutes; DONE or FAILED; power off (= terminate).
set -uxo pipefail
exec > >(tee -a /var/log/eg-recluster.log) 2>&1
PREFIX=@PREFIX@
HOURS=@HOURS@
YEAR=@YEAR@
COMMIT=@COMMIT@
shutdown -h +$((HOURS * 60)) "recluster watchdog"

apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -yq mdadm xfsprogs nvme-cli jq sysstat
# Instance-store NVMe as one RAID0 at /mnt/nvme. On 26 Nov the old `nvme list -o json` way left both i4i.32xlarge VMs
# without RAID (9 NVMe devices in lsblk, no md0), so they ran on the 400 GB root disk and the store filled it; the
# i4i.8xlarge got its RAID. Now: lsblk's model, wait until the device count is stable, retry mdadm, log every step.
nvme_setup() {
  local devs="" n=0 prev=-1 dev
  for _ in $(seq 36); do   # devices can appear late on the big types
    devs=$(lsblk -dpno NAME,MODEL | awk '/Instance Storage/{print $1}')
    n=$(echo "$devs" | grep -c /dev/)
    [ "$n" -gt 0 ] && [ "$n" = "$prev" ] && break
    prev=$n
    sleep 5
  done
  echo "instance-store devices: $n: $(echo $devs)"
  [ "$n" -gt 0 ] || return 1
  dev=$devs
  if [ "$n" -gt 1 ]; then
    for _ in 1 2 3; do
      # shellcheck disable=SC2086  # one word per device
      mdadm --create /dev/md0 --level=0 --raid-devices="$n" $devs --run --force && break
      mdadm --stop /dev/md0 2>/dev/null
      sleep 10
    done
    [ -b /dev/md0 ] || return 1
    dev=/dev/md0
  fi
  mkfs.xfs -f -K "$dev" && mkdir -p /mnt/nvme && mount -o noatime "$dev" /mnt/nvme
}
DEVS=$(lsblk -dpno NAME,MODEL | awk '/Instance Storage/{print $1}' | tr '\n' ' ')
nvme_setup 2>&1 | tee /var/log/eg-nvme.log
N=/work
[ -d /mnt/nvme ] && N=/mnt/nvme
OUT=$N/out
mkdir -p $N/repo $OUT $N/store $N/work $N/cache $N/regions
log() { echo "$(date -u +%FT%TZ) $*" | tee -a $OUT/run.log; }
fail() {
  { echo "$1"; tail -60 $OUT/run.log 2>/dev/null; } | aws s3 cp --quiet - "$PREFIX/FAILED"
  aws s3 sync --only-show-errors $OUT "$PREFIX/out/" || true
  aws s3 cp --quiet /var/log/eg-recluster.log "$PREFIX/boot.log" || true
  shutdown -h now
  exit 1
}
for _ in 1 2 3 4 5; do snap install aws-cli --classic && break; sleep 10; done
command -v aws >/dev/null || { echo "no aws cli"; shutdown -h now; exit 1; }
# Every type we start has instance-store NVMe; without it the job would run on the 400 GB root disk and fill it.
mountpoint -q /mnt/nvme || fail "no instance-store NVMe mounted at /mnt/nvme (devices: ${DEVS:-none})"
log "disk $N: $(df -h --output=size,avail $N | tail -1); $(tail -2 /var/log/eg-nvme.log | tr '\n' ' ')"
aws configure set default.s3.max_concurrent_requests 64
aws s3 cp --only-show-errors "$PREFIX/code.tgz" $N/code.tgz || fail "code.tgz download failed"
tar -xzf $N/code.tgz -C $N/repo || fail "code.tgz unpack failed"
export HOME=/root UV_PYTHON_INSTALL_DIR=/opt/uv-python
curl -LsSf https://astral.sh/uv/install.sh | sh || fail "uv install failed"
UV=/root/.local/bin/uv
(cd $N/repo && $UV sync --all-packages --frozen --no-dev) || fail "uv sync failed"

sync_up() { aws s3 sync --only-show-errors $OUT "$PREFIX/out/"; }
( while sleep 120; do sync_up; done ) &
sar -o $OUT/sar.bin 60 >/dev/null 2>&1 &
{ nproc; free -g; df -h $N; lsblk; } >$OUT/machine.txt 2>&1

export EARTHGREP_SOURCECOOP_BASE="https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/"
export EARTHGREP_GIT_SHA=$COMMIT
T=$(nproc)
MEMGB=$(free -g | awk '/^Mem:/{print $2}')
W40=$((MEMGB / 3 > 128 ? 128 : MEMGB / 3))   # 40 m readers: ~1.3 GB each while decoding (worldbuild.sh)
MB=$((MEMGB * 6 / 10))                        # shard memory budget
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
log "recluster start: year $YEAR, $T CPUs, $MEMGB GB RAM, commit ${COMMIT:0:7}"

# --- regions: the live build's file minus RO/GR, plus the 8 added countries --------------------------------------------
REGIONS=$N/regions/regions.parquet
# v1 (26 Nov) used the test bucket's worldtest/regions.parquet: a test file with 21 of the kept regions, not the live one, so v1 built
# 62 regions and its gate failed. v2 uses osm/regions.parquet (the 590 live regions with names, 27 Oct), and
# regions.py now refuses a file whose ids differ from the live build's manifest. No rebuild from geoBoundaries: their
# current release renamed regions (Argentina) and moved outlines since 26 Oct.
aws s3 cp --only-show-errors "$PREFIX/regions-old.parquet" $N/regions/old.parquet || fail "no regions-old.parquet"
B=s3://$(echo "$PREFIX" | cut -d/ -f3)
LIVE=$(aws s3 ls "$B/index/l40-$YEAR/" | awk '/PRE /{print $2}' | tr -d / | sort | tail -1)
aws s3 cp --only-show-errors "$B/index/l40-$YEAR/$LIVE/manifest.json" $N/regions/live-manifest.json ||
  fail "no live manifest for l40-$YEAR"
(cd $N/repo && $UV run --frozen --no-dev python -u infra/aws/recluster/regions.py $N/regions/old.parquet $REGIONS \
  --cache-dir $N/cache --live-manifest $N/regions/live-manifest.json) >>$OUT/run.log 2>&1 || fail "regions failed"
aws s3 cp --only-show-errors $REGIONS "$PREFIX/regions.parquet" || fail "regions upload failed"

unit() {   # unit LEVEL K SAMPLE_FRAC WORKERS
  local lv=$1 k=$2 frac=$3 w=$4
  local bid="aef-v1-$YEAR-l$lv-k$k-rc-$STAMP" t0
  t0=$(date +%s)
  if aws s3 ls "$PREFIX/done/l$lv-$YEAR" >/dev/null 2>&1; then log "skip l$lv-$YEAR (done)"; return 0; fi
  log "build l$lv-$YEAR $bid"
  (cd $N/repo && $UV run --frozen --no-dev python -u -m earthgrep_index.clusters build --build-id $bid --store $N/store \
    --scratch $N/work --cache-dir $N/cache --year $YEAR --level $lv --k $k --source sourcecoop \
    --regions served --regions-file $REGIONS --sample-frac $frac --sample-size 20000000 \
    --workers $w --threads $T --shard-workers 16 --mem-budget-gb $MB) >$OUT/build-l$lv.out 2>&1 ||
    fail "build l$lv failed"
  log "verify l$lv-$YEAR after $(($(date +%s) - t0)) s"
  (cd $N/repo && $UV run --frozen --no-dev python -u -m earthgrep_index.clusters verify --build-id $bid --store $N/store \
    --scratch $N/work --cache-dir $N/cache --year $YEAR --level $lv --k $k --source sourcecoop \
    --regions served --regions-file $REGIONS --recall-regions US-MA US-RI NL EE SI --queries 10 --conus-queries 0 \
    --source-cells 20 --min-cells 655360 --threads $T) >$OUT/verify-l$lv.out 2>&1 || log "verify l$lv failed (build kept)"
  cp $N/store/tmp-build/$bid/verify.json $OUT/verify-l$lv.json 2>/dev/null
  cp $N/store/index/l$lv-$YEAR/$bid/manifest.json $OUT/manifest-l$lv.json 2>/dev/null
  log "upload l$lv-$YEAR"
  aws configure set default.s3.max_concurrent_requests 128
  aws s3 sync --only-show-errors --exclude manifest.json $N/store/index/l$lv-$YEAR/$bid/ "$PREFIX/index/l$lv-$YEAR/$bid/" &&
    aws s3 cp --only-show-errors $N/store/index/l$lv-$YEAR/$bid/manifest.json "$PREFIX/index/l$lv-$YEAR/$bid/manifest.json" ||
    fail "upload l$lv failed"
  aws s3 sync --only-show-errors $N/store/tmp-build/$bid/steps/ "$PREFIX/index/l$lv-$YEAR/$bid/build-steps/" || true
  echo "$bid $(date -u +%FT%TZ)" | aws s3 cp --quiet - "$PREFIX/done/l$lv-$YEAR"
  rm -rf $N/store/tmp-build/$bid $N/store/index/l$lv-$YEAR/$bid $N/work/$bid
  log "end l$lv-$YEAR after $(($(date +%s) - t0)) s"
  sync_up
}
unit 40 65536 0.002 $W40
unit 320 4096 0.25 $((T * 8 > 128 ? 128 : T * 8))

sadf -j $OUT/sar.bin -- -u -r -d -n DEV >$OUT/sar.json 2>/dev/null
sync_up
aws s3 cp --quiet /var/log/eg-recluster.log "$PREFIX/boot.log" || true
echo ok | aws s3 cp --quiet - "$PREFIX/DONE"
log "recluster done"
sync_up
shutdown -h now
