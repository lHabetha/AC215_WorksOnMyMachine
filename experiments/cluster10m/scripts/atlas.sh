#!/usr/bin/env bash
# Atlas launcher (started by ~/c10/hook.sh once the study has finished). Dead-man at the deadline; the driver runs the
# atlas units it knows (c10.atlasplan, re-read between units, so phases can be added while it runs) and waits up to
# IDLE_H for new ones when none is pending; the watchdog handles STOP / STOP_NOW / the deadline. Final action:
# atlas report -> upload -> ~/c10/atlas-finished -> pause the Cloud Scheduler job -> shutdown.
set -uo pipefail
C10=$HOME/c10
V1=gs://earthgrep-dev-layers/cluster10m-$(cat "$C10/bucket-ts")
export C10_V1_BUCKET=$V1 C10_BUCKET=$V1/atlas C10_DATA=/mnt/data/atlas C10_CACHE=/mnt/data/cache
export PYTHONPATH=$C10:$HOME/repo/src/ingest
PY=$HOME/repo/experiments/bench-40m/.venv/bin/python
ulimit -n "$(ulimit -Hn)"
[[ -f $HOME/.local/bin/env ]] && source "$HOME/.local/bin/env"
exec 9>"$C10/atlas.lock"
flock -n 9 || { echo "atlas already running" >&2; exit 1; }
DL=$(cut -d' ' -f1 "$C10/DEADLINE")  # 0 = no deadline: no dead-man (the watchdog's stall guard instead)
if ((DL > 0)); then sudo shutdown -h "+$(((DL - $(date +%s)) / 60))"; else sudo shutdown -c 2>/dev/null || true; fi
bash "$HOME/repo/experiments/bench-40m/vm/setup.sh" || echo "setup failed" >&2
mkdir -p "$C10_DATA"
gcloud storage rsync --recursive --exclude='.*(__pycache__|\.pyc|lock|DEADLINE|finished|stopped|STOP|\.log|\.out).*' \
  "$C10" "$C10_BUCKET/scripts" >/dev/null 2>&1 || true
"$PY" -m c10.atlasdriver
echo "$(date -u +%FT%TZ) atlas driver exit $?"
[[ -f $C10/stopped ]] && exit 0  # the watchdog is stopping the VM
"$PY" -m c10.atlasreport || echo "atlas report failed" >&2
date -u +%FT%TZ >"$C10/atlas-finished"
for i in 1 2 3 4 5; do
  gcloud scheduler jobs pause earthgrep-c4d-autostart --location us-central1 --project earthgrep-dev >/dev/null 2>&1 && break
  sleep 15
done
echo "$(date -u +%FT%TZ) atlas done: scheduler paused, shutdown"
sudo shutdown -h now
