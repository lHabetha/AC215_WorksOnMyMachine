#!/usr/bin/env bash
# Runs ON the search box (EG_BOX=eg-search infra/aws/ops/run.sh infra/aws/massgis/to-nvme.sh [reserve_gb]).
# Copies the MassGIS archive s3://<data>/massgis/raw/<set>/ onto the instance-store NVMe at /mnt/index/massgis/raw/,
# one set at a time, newest year first. It writes only under /mnt/index/massgis and never deletes anything.
# - Waits (up to 3 days, checking every 10 min) for massgis/raw/DONE, which copy-raw.sh writes at the end.
# - Waits while the search box switch runs (unit eg-switch, infra/aws/search/vm/switch.sh) or history-sync copies the
#   change store: both fill the NVMe for hours, and this copy starts only on the free space they leave.
# - Before each set it checks room: free space after the set must stay above the reserve: the S3 mirror's growth up to
#   its cap (EARTHGREP_MIRROR_MAX_GB) plus reserve_gb (default 500 GB) for the index, change-store rebuilds and the
#   recluster. Not enough room: it waits and checks again every 10 min (up to 3 days), so it continues by itself when
#   another job frees space.
# - Low priority (ionice idle, nice 19, 16 parallel requests, 300 MB/s cap), so live searches keep the disk.
# The NVMe is empty after every stop/start of the box: run this again then (it is not a boot unit yet).
set -euo pipefail
RESERVE_GB=${1:-500}
B=s3://earthgrep-data-094028239533-usw2/massgis/raw
D=/mnt/index/massgis/raw
GB=$((1000 ** 3))
log() { echo "$(date -u +%FT%TZ) [massgis-nvme] $*"; }
mountpoint -q /mnt/index || { log "/mnt/index is not mounted"; exit 1; }
cfg=$(mktemp)
printf '[default]\nregion = us-west-2\ns3 =\n  max_concurrent_requests = 16\n  max_bandwidth = 300MB/s\n' >"$cfg"
export AWS_CONFIG_FILE=$cfg
for i in $(seq 432); do   # 432 x 10 min = 3 days
  done_list=$(aws s3 cp --quiet "$B/DONE" - 2>/dev/null || true)
  [ -n "$done_list" ] && break
  [ "$i" = 1 ] && log "waiting for $B/DONE (copy-raw.sh on the data box)"
  sleep 600
done
[ -n "$done_list" ] || { log "no $B/DONE after 3 days; stopping"; exit 1; }
busy() { systemctl is-active -q eg-switch 2>/dev/null || systemctl is-active -q history-sync 2>/dev/null ||
  [ "$(systemctl show -p ActiveState --value history-sync 2>/dev/null)" = activating ]; }
for i in $(seq 432); do   # the switch copies the new change store (~2 TB) and index; up to 3 days
  busy || break
  [ "$i" = 1 ] && log "waiting for the search box switch / history-sync to finish; checking every 10 min"
  [ "$i" = 432 ] && { log "switch still running after 3 days; stopping"; exit 1; }
  sleep 600
done
[ -f /var/log/eg-switch.log ] && log "switch log: $(tail -n 1 /var/log/eg-switch.log)"
mirror_gb=$(sed -n 's/.*EARTHGREP_MIRROR_MAX_GB: *"\([0-9]*\)".*/\1/p' \
  /opt/earthgrep/search/repo/infra/compose/aws-search.yml 2>/dev/null | head -1 || true)
mirror_gb=${mirror_gb:-200}
mkdir -p "$D"
echo "$done_list" | grep -v '^#' | while read -r set files bytes; do
  [ -n "$set" ] || continue
  have_set=$(du -sb "$D/$set" 2>/dev/null | cut -f1 || echo 0)
  for i in $(seq 432); do
    mirror_now=$(du -sB1 /mnt/index/.remote 2>/dev/null | cut -f1 || echo 0)
    mirror_left=$((mirror_gb * GB - mirror_now)); [ "$mirror_left" -gt 0 ] || mirror_left=0
    free=$(df --output=avail -B1 /mnt/index | tail -1)
    need=$((bytes - have_set)); [ "$need" -gt 0 ] || need=0
    if [ $((free - need)) -ge $((mirror_left + RESERVE_GB * GB)) ]; then break; fi
    [ "$i" = 1 ] && log "waiting for room for $set: needs $((need / GB)) GB, free $((free / GB)) GB, keeps" \
      "$((mirror_left / GB)) GB for the S3 mirror + $RESERVE_GB GB reserve; checking every 10 min"
    [ "$i" = 432 ] && { log "no room for $set after 3 days; stopping"; exit 1; }
    sleep 600
  done
  log "copying $set ($files files, $((bytes / GB)) GB); free now $(($(df --output=avail -B1 /mnt/index | tail -1) / GB)) GB"
  t0=$(date +%s)
  ionice -c3 nice -n 19 aws s3 sync --only-show-errors "$B/$set/" "$D/$set/"
  log "done $set in $(($(date +%s) - t0)) s; free now $(($(df --output=avail -B1 /mnt/index | tail -1) / GB)) GB"
done
echo "$done_list" >/mnt/index/massgis/raw/DONE
log "all sets on the NVMe: $(du -sh "$D" | cut -f1) in $D"
df -h /mnt/index | tail -1
