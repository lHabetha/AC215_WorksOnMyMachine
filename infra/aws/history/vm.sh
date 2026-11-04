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

W=/work
OUT=$W/out
mkdir -p $W/repo $OUT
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
# shellcheck disable=SC2086  # ARGS are words on purpose
$UV run --package earthgrep-search --frozen --no-dev python -m earthgrep_search.history "$JOB" "s3://$BUCKET" \
  --out $OUT $ARGS >>$OUT/run.log 2>&1
rc=$?
kill $SYNCER 2>/dev/null
nproc >$OUT/nproc; free -g >$OUT/free
sync_up
aws s3 cp --quiet /var/log/eg-history.log "$PREFIX/boot.log" || true
[ $rc = 0 ] || fail "job exited with $rc"
echo ok | aws s3 cp --quiet - "$PREFIX/DONE"
shutdown -h now
