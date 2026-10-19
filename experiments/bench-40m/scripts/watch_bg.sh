#!/usr/bin/env bash
# From the Mac: wait until a scripts/bg.sh job on the VM ends, then print how it ended and the tail of its log.
# Ends with: FINISHED (exit 0), FAILED (exit != 0), DIED (tmux session gone without an exit code) or UNREACHABLE
# (3 ssh failures in a row; prints the VM status, which shows a spot preemption as TERMINATED). Exit status 0 only
# for FINISHED. While the job runs, the log's last line is echoed every --every seconds.
#   scripts/watch_bg.sh NAME [--vm earthgrep-bench-c4d] [--zone us-central1-b] [--every 60]
set -uo pipefail

VM=earthgrep-bench-c4d
ZONE=us-central1-b
EVERY=60
name=${1:?usage: $0 NAME [--vm VM] [--zone ZONE] [--every SECONDS]}
shift
while [[ $# -gt 0 ]]; do
  case $1 in
    --vm) VM=$2; shift 2 ;;
    --zone) ZONE=$2; shift 2 ;;
    --every) EVERY=$2; shift 2 ;;
    *) echo "unknown argument $1" >&2; exit 2 ;;
  esac
done
export CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep

probe='d=${BG_DIR:-$HOME/bg}; n='"$name"'
if [[ -f $d/$n.exit ]]; then echo "STATE exit $(cat $d/$n.exit)"
elif tmux has-session -t "=$n" 2>/dev/null; then echo STATE running
elif [[ -f $d/$n.log ]]; then echo STATE died
else echo STATE unknown; fi
tail -n 1 $d/$n.log 2>/dev/null || true'

fails=0
while true; do
  if out=$(gcloud compute ssh "$VM" --zone="$ZONE" --quiet --command="$probe" 2>/dev/null); then
    fails=0
    state=$(sed -n 's/^STATE //p' <<<"$out")
    case $state in
      running) echo "$(date +%H:%M:%S) running: $(tail -n 1 <<<"$out")" ;;
      "exit 0") echo "FINISHED $name"; break ;;
      exit*) echo "FAILED $name ($state)"; break ;;
      died) echo "DIED $name: tmux session gone, no exit code"; break ;;
      *) echo "UNKNOWN $name: no log, no session"; break ;;
    esac
  else
    fails=$((fails + 1))
    if [[ $fails -ge 3 ]]; then
      echo "UNREACHABLE $VM: $(gcloud compute instances describe "$VM" --zone="$ZONE" --format='value(status)')"
      exit 1
    fi
  fi
  sleep "$EVERY"
done
gcloud compute ssh "$VM" --zone="$ZONE" --quiet --command="tail -n 25 \${BG_DIR:-\$HOME/bg}/$name.log"
[[ $state == "exit 0" ]]
