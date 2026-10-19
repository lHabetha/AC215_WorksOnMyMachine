#!/usr/bin/env bash
# Study launcher and @reboot hook (crontab: @reboot sleep 60 && bash ~/c10/study.sh >> ~/c10/study.log 2>&1).
# - Cloud Scheduler job earthgrep-c4d-autostart (every 5 min) restarts the VM after a preemption; it is PAUSED before
#   every intentional shutdown below.
# - Hard deadline ~/c10/study-deadline (epoch; copy in the bucket's study/DEADLINE): past it, pause the job and shut
#   down. Otherwise the dead-man `shutdown -h` is armed at the deadline, and the driver gets a watchdog that stops it
#   45 min before, so the final report, the upload and the pause always happen in time.
# - ~/c10/study-finished makes this hook inert once the study is over (a VM started later for other work is left alone).
set -uo pipefail

C10=$HOME/c10
TS=$(cat "$C10/bucket-ts")
export C10_V1_BUCKET=gs://earthgrep-dev-layers/cluster10m-$TS
export C10_BUCKET=$C10_V1_BUCKET/study C10_DATA=/mnt/data/study C10_CACHE=/mnt/data/cache C10_REPORT=c10.studyreport
export PYTHONPATH=$C10:$HOME/repo/src/ingest  # earthgrep_ingest is not in the bench-40m venv
PY=$HOME/repo/experiments/bench-40m/.venv/bin/python
JOB=earthgrep-c4d-autostart
ulimit -n "$(ulimit -Hn)"
[[ -f $HOME/.local/bin/env ]] && source "$HOME/.local/bin/env"

pause_job() {
  for i in 1 2 3 4 5; do
    gcloud scheduler jobs pause "$JOB" --location us-central1 --project earthgrep-dev >/dev/null 2>&1 && \
      { echo "$(date -u +%FT%TZ) scheduler job paused"; return 0; }
    sleep 20
  done
  echo "$(date -u +%FT%TZ) could not pause the scheduler job" >&2
}

exec 9>"$C10/study.lock"
flock -n 9 || { echo "another study run is active" >&2; exit 1; }
[[ -f $C10/study-finished ]] && { echo "$(date -u +%FT%TZ) study already finished; nothing to do"; exit 0; }
DL=$(cat "$C10/study-deadline")
now=$(date +%s)
if ((now >= DL)); then
  echo "$(date -u +%FT%TZ) past the deadline: pause the scheduler job and shut down"
  gcloud storage cp "$C10/study.log" "$C10_BUCKET/study.log" >/dev/null 2>&1 || true
  pause_job
  sudo shutdown -h now
  exit 0
fi
sudo shutdown -h "+$(((DL - now) / 60))"
echo "$(date -u +%FT%TZ) dead-man armed at the deadline"

bash "$HOME/repo/experiments/bench-40m/vm/setup.sh" || echo "setup failed" >&2
mkdir -p "$C10_DATA" "$C10_CACHE"
gcloud storage rsync --recursive --exclude='.*(__pycache__|\.pyc|lock|deadline|finished|\.log).*' "$C10" \
  "$C10_BUCKET/scripts" >/dev/null 2>&1 || true
soft=$((DL - 45 * 60 - $(date +%s)))
if ((soft > 0)); then
  timeout --kill-after=120 "${soft}s" "$PY" -m c10.studydriver
  echo "$(date -u +%FT%TZ) study driver exit $?"
fi
"$PY" -m c10.studyreport || echo "final report failed" >&2
gcloud storage cp "$C10/study.log" "$C10_BUCKET/study.log" >/dev/null 2>&1 || true
date -u +%FT%TZ >"$C10/study-finished"
pause_job
echo "$(date -u +%FT%TZ) shutdown"
sudo shutdown -h now
