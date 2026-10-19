#!/usr/bin/env bash
# ExecStop of c10-handover.service (runs at every shutdown, before the network goes down). The study's last action
# pauses the Cloud Scheduler job and shuts down; when that happens with the study finished, the atlas not finished,
# no stop requested and the deadline ahead, this resumes the job, so the VM restarts within ~5 min and the @reboot
# hook starts the atlas (the study's final pause + shutdown thus moves to the end of the atlas).
#   HANDOVER_DRY=1 bash handover.sh   -> only logs the decision
C10=/home/linushabetha/c10
LOG=$C10/handover.log
now=$(date +%s)
why=""
[[ -f $C10/study-finished ]] || why="study not finished"
[[ -f $C10/atlas-finished ]] && why="atlas finished"
[[ -f $C10/stopped ]] && why="stop requested ($(cat $C10/stopped))"
DL=$(cut -d' ' -f1 $C10/DEADLINE)
((DL > 0 && now >= DL)) && why="past the deadline"
if [[ -n $why ]]; then
  echo "$(date -u +%FT%TZ) handover: no resume ($why)" >>"$LOG"
  exit 0
fi
if [[ -n ${HANDOVER_DRY:-} ]]; then
  echo "$(date -u +%FT%TZ) handover: DRY RUN, would resume the job" >>"$LOG"
  exit 0
fi
for i in 1 2 3; do
  gcloud scheduler jobs resume earthgrep-c4d-autostart --location us-central1 --project earthgrep-dev >>"$LOG" 2>&1 && \
    { echo "$(date -u +%FT%TZ) handover: job resumed (study done -> atlas)" >>"$LOG"; exit 0; }
  sleep 5
done
echo "$(date -u +%FT%TZ) handover: resume FAILED" >>"$LOG"
