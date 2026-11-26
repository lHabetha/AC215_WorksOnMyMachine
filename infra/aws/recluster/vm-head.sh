#!/bin/bash
# First part of every recluster VM's user data (lib.sh `userdata` puts the step's body after it and fills @PREFIX@,
# @HOURS@, @COMMIT@, @YEAR@, @RC@). Watchdog, NVMe RAID0 at /mnt/nvme, aws cli, code from S3, uv env; out/ to S3
# every 2 minutes; fail() writes FAILED and powers off (= terminate: started with shutdown behaviour "terminate").
set -uxo pipefail
exec > >(tee -a /var/log/eg-recluster.log) 2>&1
PREFIX=@PREFIX@
HOURS=@HOURS@
YEAR=@YEAR@
COMMIT=@COMMIT@
RC=@RC@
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
PY() { (cd $N/repo && $UV run --frozen --no-dev python -u "$@"); }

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
finish() {   # the end of every body: machine stats, logs, DONE, power off
  sadf -j $OUT/sar.bin -- -u -r -d -n DEV >$OUT/sar.json 2>/dev/null
  sync_up
  aws s3 cp --quiet /var/log/eg-recluster.log "$PREFIX/boot.log" || true
  echo ok | aws s3 cp --quiet - "$PREFIX/DONE"
  log "done"
  sync_up
  shutdown -h now
}
