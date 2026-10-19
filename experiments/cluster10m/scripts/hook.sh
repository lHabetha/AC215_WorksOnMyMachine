#!/usr/bin/env bash
# @reboot hook of the study + atlas runs (crontab: @reboot sleep 60 && bash ~/c10/hook.sh >> ~/c10/hook.log 2>&1).
# FIRST: the deadline (~/c10/DEADLINE), atlas/control/STOP or STOP_NOW in the bucket (object or Console folder), or a
# previous stop (~/c10/stopped) -> pause the Cloud Scheduler job and shut down again. Otherwise start the watchdog,
# then the study (if not finished; its end hands over via c10-handover.service) or the atlas (if not finished).
set -uo pipefail
C10=$HOME/c10
V1=gs://earthgrep-dev-layers/cluster10m-$(cat "$C10/bucket-ts")
JOB=earthgrep-c4d-autostart
[[ -f $HOME/.local/bin/env ]] && source "$HOME/.local/bin/env"
echo "$(date -u +%FT%TZ) boot" >>"$C10/boots.log"
stop_now() {
  echo "$(date -u +%FT%TZ) hook: $1 -> pause the scheduler job and shut down"
  for i in 1 2 3 4 5; do
    gcloud scheduler jobs pause "$JOB" --location us-central1 --project earthgrep-dev >/dev/null 2>&1 && break
    sleep 15
  done
  gcloud storage cp "$C10/hook.log" "$V1/atlas/control/logs/hook.log" >/dev/null 2>&1 || true
  sudo shutdown -h now
  exit 0
}
DL=$(cut -d' ' -f1 "$C10/DEADLINE")  # 0 = no deadline (since 17 Oct)
((DL > 0 && $(date +%s) >= DL)) && stop_now "past the deadline"
[[ -f $C10/stopped ]] && stop_now "stopped earlier ($(cat "$C10/stopped"))"
names=$(gcloud storage ls "$V1/atlas/control/" 2>/dev/null | sed -e 's|/$||' -e 's|.*/||')
grep -qx -e STOP -e STOP_NOW <<<"$names" && stop_now "control object $(grep -x -e STOP -e STOP_NOW <<<"$names" | head -1)"
tmux has-session -t watchdog 2>/dev/null || tmux new-session -d -s watchdog \
  "cd $C10 && PYTHONPATH=$C10 $HOME/repo/experiments/bench-40m/.venv/bin/python -m c10.watchdog >> $C10/watchdog.out 2>&1"
if [[ ! -f $C10/study-finished ]]; then
  echo "$(date -u +%FT%TZ) hook: study"
  bash "$C10/study.sh" >>"$C10/study.log" 2>&1
elif [[ ! -f $C10/atlas-finished ]]; then
  echo "$(date -u +%FT%TZ) hook: atlas"
  bash "$C10/atlas.sh" >>"$C10/atlas.log" 2>&1
else
  echo "$(date -u +%FT%TZ) hook: study and atlas finished; nothing to do"
fi
