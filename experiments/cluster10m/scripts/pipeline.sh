#!/usr/bin/env bash
# cluster10m night run: launcher and @reboot resume hook (crontab: @reboot sleep 60 && bash ~/c10/pipeline.sh).
#   bash ~/c10/pipeline.sh          the run: dead-man, setup, python -m c10.driver, final upload, shutdown
#   bash ~/c10/pipeline.sh smoke    tiny end-to-end check (own data dir and bucket sub-prefix, no shutdown)
# The dead-man deadline lives in ~/c10/deadline (epoch seconds, written at the first launch); a restart re-arms
# `shutdown -h` with the time left. A lock keeps a second copy from running.
set -uo pipefail

C10=$HOME/c10
MODE=${1:-run}
TS=$(cat "$C10/bucket-ts")  # fixed at the first launch: every resume writes to the same prefix
export C10_BUCKET=gs://earthgrep-dev-layers/cluster10m-$TS C10_DATA=/mnt/data/c10 C10_CACHE=/mnt/data/cache
DEADMAN_H=36
if [[ $MODE == smoke ]]; then
  export C10_BUCKET=$C10_BUCKET/smoke C10_DATA=/mnt/data/c10-smoke
fi
export PYTHONPATH=$C10:$HOME/repo/src/ingest  # earthgrep_ingest is not in the bench-40m venv
PY=$HOME/repo/experiments/bench-40m/.venv/bin/python
ulimit -n "$(ulimit -Hn)"  # LayerView memory-maps every tile (1,532 at l320): the default 1,024 fds is too few
[[ -f $HOME/.local/bin/env ]] && source "$HOME/.local/bin/env"

exec 9>"$C10/lock"
flock -n 9 || { echo "another pipeline is running" >&2; exit 1; }

if [[ $MODE == run ]]; then
  # the @reboot hook must not touch a VM started later for other work
  [[ -f $C10/finished ]] && { echo "$(date -u +%FT%TZ) run already finished; nothing to do"; exit 0; }
  [[ -f $C10/deadline ]] || echo $(($(date +%s) + DEADMAN_H * 3600)) >"$C10/deadline"
  left=$((($(cat "$C10/deadline") - $(date +%s)) / 60))
  if ((left <= 0)); then sudo shutdown -h now; exit 0; fi
  sudo shutdown -h "+$left"
  echo "$(date -u +%FT%TZ) dead-man armed: shutdown in $left min"
fi

bash "$HOME/repo/experiments/bench-40m/vm/setup.sh" || { echo "setup failed" >&2; }
mkdir -p "$C10_DATA" "$C10_CACHE"
gcloud storage rsync --recursive --exclude='.*(__pycache__|\.pyc|lock|deadline).*' "$C10" "$C10_BUCKET/scripts" \
  >/dev/null 2>&1 || true
"$PY" -m c10.driver $([[ $MODE == smoke ]] && echo --smoke)
echo "$(date -u +%FT%TZ) driver exit $?"
gcloud storage cp "$C10/pipeline-$MODE.log" "$C10_BUCKET/pipeline-$MODE.log" >/dev/null 2>&1 || true
if [[ $MODE == run ]]; then
  gcloud storage cp "$C10_DATA/REPORT.md" "$C10_BUCKET/REPORT.md" || true
  date -u +%FT%TZ >"$C10/finished"
  echo "$(date -u +%FT%TZ) shutdown"
  sudo shutdown -h now
fi
