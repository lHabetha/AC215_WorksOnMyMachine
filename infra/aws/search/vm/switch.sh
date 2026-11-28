#!/usr/bin/env bash
# Switch the search box to the builds that infra/aws/search/sources.env names (docs/hot-cold-tiers.md, "Switching to
# the 2025 recluster"). Started by `infra/aws/search/deploy.sh switch` as the transient unit eg-switch, after the
# normal deploy has put the new sources.env and sync scripts in place. Log: /var/log/eg-switch.log.
#   1. history-sync: removes the old change store from the NVMe (it stays in S3) and copies the new store's hot
#      regions. Change searches pause until the copy is done.
#   2. Right after the removal, restart search once, so it stops mapping the deleted files and df counts them free.
#   3. index-sync --keep-ready: copies the new 40 m / 320 m builds next to the ones serving (the old ones stay).
#   4. Restart search: it loads the newest build of each layer and the new change store.
set -uo pipefail
exec >>/var/log/eg-switch.log 2>&1
log() { echo "$(date -u +%FT%TZ) switch: $*"; }
R=/opt/earthgrep/search/repo
restart_search() { (cd "$R" && docker compose restart search) && log "search restarted"; }
want=$(grep -E '^EARTHGREP_HISTORY_STORE_KEY=' "$R/infra/aws/search/sources.env" | cut -d= -f2- | tr -d '"')
log "start: store key ${want:-<newest>}, now serving $(readlink /mnt/index/history/current 2>/dev/null || echo none)"
df -h /mnt/index | tail -1

since=$(date '+%F %T')
systemctl start --no-block history-sync
for _ in $(seq 1 120); do   # up to 20 min for the removal (history-sync may wait out its 10 min retry delay)
  journalctl -u history-sync --since "$since" -o cat --no-pager | grep -qE 'old store files removed|copying|already' && break
  sleep 10
done
journalctl -u history-sync --since "$since" -o cat --no-pager | tail -5
restart_search
df -h /mnt/index | tail -1

for _ in $(seq 1 720); do   # up to 12 h for the copy (history-sync retries every 10 min on its own)
  systemctl is-active -q history-sync || [ "$(systemctl show -p ActiveState --value history-sync)" = activating ] || break
  sleep 60
done
journalctl -u history-sync --since "$since" -o cat --no-pager | tail -5
id=$(readlink /mnt/index/history/current 2>/dev/null || true)
src=$(cat "/mnt/index/history/$id/SOURCE" 2>/dev/null || true)
if [ -z "$id" ] || { [ -n "$want" ] && [ "${src%/}" != "${want%/}" ]; }; then
  log "FAILED: change store is '${id:-none}' from '${src:-?}', want '$want'"; exit 1
fi
log "change store $id from $src"

log "index-sync --keep-ready"
/opt/earthgrep/index-sync.sh --keep-ready || { log "FAILED: index-sync"; exit 1; }
ls /mnt/index
restart_search
df -h /mnt/index | tail -1
log "done"
