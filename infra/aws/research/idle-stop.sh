#!/bin/bash
# Stops this VM after IDLE_HOURS without work. Runs every minute (eg-idle-stop.timer). "Work" in the last minute:
# 1-minute load average >= 0.5, or more than 1 MB/s of network traffic (downloads, S3 reads). An open SSH or terminal
# session alone does not count, so a forgotten VS Code window cannot keep the VM running. State lives in /run, so every
# boot starts a fresh IDLE_HOURS. Shutting down = stop (instance-initiated shutdown behaviour), the disk is kept.
set -euo pipefail
source /etc/earthgrep-research.env  # IDLE_HOURS
STATE=/run/eg-idle
mkdir -p "$STATE"
now=$(date +%s)

bytes=$(awk 'NR > 2 && $1 != "lo:" { sum += $2 + $10 } END { print sum + 0 }' /proc/net/dev)
prev=$(cat "$STATE/bytes" 2>/dev/null || echo "$bytes")
prev_t=$(cat "$STATE/bytes_t" 2>/dev/null || echo "$now")
echo "$bytes" >"$STATE/bytes"
echo "$now" >"$STATE/bytes_t"
rate=$(((bytes - prev) / ((now - prev_t) > 0 ? (now - prev_t) : 1)))
load=$(cut -d' ' -f1 /proc/loadavg)

if awk -v l="$load" 'BEGIN { exit !(l >= 0.5) }' || ((rate > 1000000)); then
  rm -f "$STATE/idle_since"
  exit 0
fi
[[ -f "$STATE/idle_since" ]] || echo "$now" >"$STATE/idle_since"
idle=$((now - $(cat "$STATE/idle_since")))
if ((idle >= IDLE_HOURS * 3600)); then
  logger -t eg-idle-stop "idle for ${IDLE_HOURS} h (load $load, ${rate} B/s): stopping"
  wall "Earthgrep research VM: idle for ${IDLE_HOURS} h, stopping now." 2>/dev/null || true
  shutdown -h now
fi
