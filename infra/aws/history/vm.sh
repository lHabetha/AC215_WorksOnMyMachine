#!/bin/bash
# EC2 user data of the change-store build VM (history-vm.sh fills @PREFIX@, @BUCKET@, @JOB@, @HOURS@, @ARGS@). Runs once
# as root at first boot: watchdog, tools, code from S3, uv env, the job; out/ goes to S3 every 2 minutes; then DONE or
# FAILED and power off (= terminate: the instance was started with shutdown behaviour "terminate").
# build: the selected rows (scratch/sel/) are copied to s3://<data>/history/build/sel/ every 5 minutes and when the
# job ends, and copied back at the start, so a stopped or failed build resumes where it was (the job checks tau and
# layout per region). After the store is uploaded, that copy is deleted.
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
SELS3=s3://$BUCKET/history/build/sel/
sel_up() { [ "$JOB" = build ] && aws s3 sync --only-show-errors --exclude ".*" "$SCRATCH/sel/" "$SELS3"; }
fail() {
  sel_up || true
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
SELSYNC=""
if [ "$JOB" = build ]; then
  aws configure set default.s3.max_concurrent_requests 64
  mkdir -p "$SCRATCH/sel"
  echo "$(date -u +%FT%TZ) copying back $SELS3" >>$OUT/run.log
  aws s3 sync --only-show-errors "$SELS3" "$SCRATCH/sel/" || fail "sel download failed"
  echo "$(date -u +%FT%TZ) sel: $(find "$SCRATCH/sel" -name '*.json' | wc -l) regions copied back" >>$OUT/run.log
  ( while sleep 300; do sel_up; done ) &
  SELSYNC=$!
fi

cd $W/repo || fail "no repo"
EXTRA=""
[ "$JOB" = build ] && EXTRA="--scratch $SCRATCH"
# shellcheck disable=SC2086  # ARGS and EXTRA are words on purpose
$UV run --package earthgrep-search --frozen --no-dev python -m earthgrep_search.history "$JOB" "s3://$BUCKET" \
  --out $OUT $EXTRA $ARGS >>$OUT/run.log 2>&1
rc=$?
kill $SYNCER $SELSYNC 2>/dev/null
nproc >$OUT/nproc; free -g >$OUT/free
sync_up
aws s3 cp --quiet /var/log/eg-history.log "$PREFIX/boot.log" || true
[ $rc = 0 ] || fail "job exited with $rc"
if [ "$JOB" = build ] && [ -f "$SCRATCH/store/manifest.json" ]; then
  aws configure set default.s3.max_concurrent_requests 128
  aws s3 sync --only-show-errors "$SCRATCH/store" "$PREFIX/store/" || fail "store upload failed"
  du -sb "$SCRATCH/store" >$OUT/store-bytes
  aws s3 cp --only-show-errors "$PREFIX/store/manifest.json" - >/dev/null || fail "store upload not visible"
  # the in-between copy (Linus, 5 Nov 2026); the role has no s3:DeleteObject yet, so this fails until it is added
  aws s3 rm --recursive --only-show-errors "$SELS3" || echo "sel copy not deleted (no permission)" >>$OUT/run.log
  sync_up
elif [ "$JOB" = build ]; then
  sel_up || fail "sel upload failed"   # --select-only (a trial): keep the copy for the full build
fi
echo ok | aws s3 cp --quiet - "$PREFIX/DONE"
shutdown -h now
