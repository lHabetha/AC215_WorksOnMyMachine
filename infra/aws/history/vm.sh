#!/bin/bash
# EC2 user data of the change-store build VM (history-vm.sh fills @PREFIX@, @BUCKET@, @JOB@, @HOURS@, @ARGS@). Runs once
# as root at first boot: watchdog, tools, code from S3, uv env, the job; out/ goes to S3 every 2 minutes; then DONE or
# FAILED and power off (= terminate: the instance was started with shutdown behaviour "terminate").
set -uxo pipefail
exec > >(tee -a /var/log/eg-history.log) 2>&1
PREFIX=@PREFIX@
BUCKET=@BUCKET@
JOB=@JOB@
HOURS=@HOURS@
ARGS="@ARGS@"
shutdown -h +$((HOURS * 60)) "history watchdog"

# Instance store NVMe (build VMs): every "Amazon EC2 NVMe Instance Storage" device, striped into one RAID0 at /mnt/nvme
# (as experiments/aws-320m/vm/bootstrap.sh). Without one, scratch is on the root volume.
apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -yq mdadm xfsprogs nvme-cli jq
DEVS=$(nvme list -o json 2>/dev/null | jq -r '.Devices[] | select(.ModelNumber | test("Instance Storage")) | .DevicePath')
DEV=""
if [ -n "$DEVS" ]; then
  if [ "$(echo "$DEVS" | wc -l)" -gt 1 ]; then
    # shellcheck disable=SC2086  # one word per device
    mdadm --create /dev/md0 --level=0 --raid-devices="$(echo "$DEVS" | wc -l)" $DEVS --run && DEV=/dev/md0
  else
    DEV=$DEVS
  fi
  [ -n "$DEV" ] && mkfs.xfs -f "$DEV" && mkdir -p /mnt/nvme && mount -o noatime "$DEV" /mnt/nvme
fi
W=/work
[ -d /mnt/nvme ] && W=/mnt/nvme
OUT=$W/out
SCRATCH=$W/scratch
mkdir -p $W/repo $OUT $SCRATCH
fail() {
  { echo "$1"; tail -40 $OUT/run.log 2>/dev/null; } | aws s3 cp --quiet - "$PREFIX/FAILED"
  aws s3 cp --quiet /var/log/eg-history.log "$PREFIX/boot.log" || true
  shutdown -h now
  exit 1
}
for _ in 1 2 3 4 5; do snap install aws-cli --classic && break; sleep 10; done
command -v aws >/dev/null || { echo "no aws cli"; shutdown -h now; exit 1; }
aws s3 cp --only-show-errors "$PREFIX/code.tgz" $W/code.tgz || fail "code.tgz download failed"
tar -xzf $W/code.tgz -C $W/repo || fail "code.tgz unpack failed"
export HOME=/root UV_PYTHON_INSTALL_DIR=/opt/uv-python
curl -LsSf https://astral.sh/uv/install.sh | sh || fail "uv install failed"
UV=/root/.local/bin/uv
(cd $W/repo && $UV sync --package earthgrep-search --frozen --no-dev) || fail "uv sync failed"

sync_up() { aws s3 sync --only-show-errors $OUT "$PREFIX/out/"; }
( while sleep 120; do sync_up; done ) &
SYNCER=$!

cd $W/repo || fail "no repo"
EXTRA=""
[ "$JOB" = build ] && EXTRA="--scratch $SCRATCH"
# shellcheck disable=SC2086  # ARGS and EXTRA are words on purpose
$UV run --package earthgrep-search --frozen --no-dev python -m earthgrep_search.history "$JOB" "s3://$BUCKET" \
  --out $OUT $EXTRA $ARGS >>$OUT/run.log 2>&1
rc=$?
kill $SYNCER 2>/dev/null
nproc >$OUT/nproc; free -g >$OUT/free
sync_up
aws s3 cp --quiet /var/log/eg-history.log "$PREFIX/boot.log" || true
[ $rc = 0 ] || fail "job exited with $rc"
if [ "$JOB" = build ]; then
  aws configure set default.s3.max_concurrent_requests 128
  aws s3 sync --only-show-errors "$SCRATCH/store" "$PREFIX/store/" || fail "store upload failed"
  du -sb "$SCRATCH/store" >$OUT/store-bytes
  sync_up
fi
echo ok | aws s3 cp --quiet - "$PREFIX/DONE"
shutdown -h now
