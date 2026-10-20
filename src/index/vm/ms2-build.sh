#!/usr/bin/env bash
# Run (or resume) the CONUS cluster-index build natively on the bench VM (docs/ms2/index-build.md).
#   ~/ms2/ms2-build.sh BUILD_ID          from an @reboot cron line too: after a spot preemption the VM comes back with a
#                                        blank local SSD, and every step resumes from the chunks in the bucket.
# Expects ~/ms2/repo.tgz (git archive of the branch) and ~/ms2/GIT_SHA next to this script. Logs: ~/ms2/logs/.
set -uo pipefail
BUILD_ID=${1:?build id}
HERE=$HOME/ms2
STORE=${EARTHGREP_STORE:-gs://earthgrep-dev-layers}
EXTRA=${EARTHGREP_BUILD_ARGS:---k 65536}
LOGS=$HERE/logs
mkdir -p "$LOGS"
[[ -e $HERE/finished-$BUILD_ID ]] && { echo "build $BUILD_ID already finished"; exit 0; }
exec >>"$LOGS/run-$BUILD_ID.log" 2>&1
echo "=== $(date -u +%FT%TZ) start $BUILD_ID"

rm -rf "$HERE/repo" && mkdir -p "$HERE/repo" && tar -xzf "$HERE/repo.tgz" -C "$HERE/repo" || exit 1
# local NVMe RAID0 at /mnt/data (blank after a stop or preemption), packages, uv
bash "$HERE/repo/experiments/bench-40m/vm/setup.sh" || exit 1
source "$HOME/.local/bin/env"
cd "$HERE/repo"
export UV_PROJECT_ENVIRONMENT=$HERE/venv EARTHGREP_GIT_SHA=$(cat "$HERE/GIT_SHA") EARTHGREP_DATA_DIR=/mnt/data/ms2
uv sync --frozen --all-packages --no-dev -q || exit 1
ulimit -n 65536
mkdir -p /mnt/data/ms2
run() { uv run --no-sync python -u -m earthgrep_index.clusters "$@" --build-id "$BUILD_ID" --store "$STORE" --scratch /mnt/data/ms2/work; }

ok=0
for attempt in 1 2 3; do
  if run build $EXTRA; then ok=1; break; fi
  echo "=== $(date -u +%FT%TZ) build attempt $attempt failed; retrying (resumes)"
  sleep 30
done
[[ $ok == 1 ]] || exit 1
echo "=== $(date -u +%FT%TZ) build done"
run verify $EXTRA > "$LOGS/verify-$BUILD_ID.json" || echo "verify exited non-zero"
gcloud storage cp "$LOGS"/* "$STORE/tmp-build/$BUILD_ID/logs/" -q || true
touch "$HERE/finished-$BUILD_ID"
echo "=== $(date -u +%FT%TZ) finished"
