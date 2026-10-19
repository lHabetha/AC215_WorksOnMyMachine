#!/usr/bin/env bash
# cluster10m v2 (converged k-means + OSM 10 m vs 40 m): launcher and @reboot resume hook
# (crontab: @reboot sleep 60 && bash ~/c10/pipeline2.sh >> ~/c10/pipeline2.log 2>&1).
# Dead-man: the run's 36 h deadline in ~/c10/deadline (kept from v1), re-armed at every (re)start. A lock keeps a
# second copy from running; ~/c10/finished-v2 makes the hook inert once the run is over. Last action: shutdown.
set -uo pipefail

C10=$HOME/c10
TS=$(cat "$C10/bucket-ts")
export C10_V1_BUCKET=gs://earthgrep-dev-layers/cluster10m-$TS
export C10_BUCKET=$C10_V1_BUCKET/v2 C10_DATA=/mnt/data/c10v2 C10_CACHE=/mnt/data/cache C10_REPORT=c10.report2
export PYTHONPATH=$C10:$HOME/repo/src/ingest  # earthgrep_ingest is not in the bench-40m venv
PY=$HOME/repo/experiments/bench-40m/.venv/bin/python
ulimit -n "$(ulimit -Hn)"  # LayerView memory-maps every tile
[[ -f $HOME/.local/bin/env ]] && source "$HOME/.local/bin/env"

exec 9>"$C10/lock"
flock -n 9 || { echo "another pipeline is running" >&2; exit 1; }
[[ -f $C10/finished-v2 ]] && { echo "$(date -u +%FT%TZ) v2 already finished; nothing to do"; exit 0; }
left=$((($(cat "$C10/deadline") - $(date +%s)) / 60))
if ((left <= 0)); then sudo shutdown -h now; exit 0; fi
sudo shutdown -h "+$left"
echo "$(date -u +%FT%TZ) dead-man armed: shutdown in $left min"

bash "$HOME/repo/experiments/bench-40m/vm/setup.sh" || echo "setup failed" >&2
mkdir -p "$C10_DATA" "$C10_CACHE"
gcloud storage rsync --recursive --exclude='.*(__pycache__|\.pyc|lock|deadline|finished).*' "$C10" "$C10_BUCKET/scripts" \
  >/dev/null 2>&1 || true
"$PY" -m c10.driver2
echo "$(date -u +%FT%TZ) driver2 exit $?"
gcloud storage cp "$C10/pipeline2.log" "$C10_BUCKET/pipeline2.log" >/dev/null 2>&1 || true
# the root REPORT.md becomes the v2 report; the v1 report is kept beside it (copied once, never overwritten)
gcloud storage ls "$C10_V1_BUCKET/REPORT-v1-early-centroids.md" >/dev/null 2>&1 ||
  gcloud storage cp "$C10_V1_BUCKET/REPORT.md" "$C10_V1_BUCKET/REPORT-v1-early-centroids.md"
gcloud storage cp "$C10_DATA/REPORT.md" "$C10_BUCKET/REPORT.md" || true
gcloud storage cp "$C10_DATA/REPORT.md" "$C10_V1_BUCKET/REPORT.md" || true
date -u +%FT%TZ >"$C10/finished-v2"
echo "$(date -u +%FT%TZ) shutdown"
sudo shutdown -h now
