#!/usr/bin/env bash
# Runs ON the search box, as root (sent by `infra/aws/search/deploy.sh history` over SSM). Installs and starts
# history-sync.service, which copies the change store (docs/multiyear-change-store.md) onto the instance-store NVMe:
# the newest s3://<data>/history/build/<run>/store/ that has a DONE marker -> /mnt/index/history/<build_id>/, then
# /mnt/index/history/current -> <build_id>. The search service loads it from there (EARTHGREP_HISTORY_DIRS in
# infra/compose/aws-search.yml) and retries every minute until it is there.
# The NVMe is empty after every stop/start, so the unit runs at each boot, after index-sync.service (the index first).
# It is installed by this script, not by the box's user data (changing that through Pulumi would replace the box).
# vm/deploy-search.sh re-installs it with --no-start at every search deploy, so the box runs the deployed version.
# Hot/cold tiers (docs/hot-cold-tiers.md): only the hot countries' store files are copied
# (src/common/earthgrep/data/hot_countries.txt); the search service reads the others' rows from S3 on demand. The room
# check counts only the files that are copied. EARTHGREP_HISTORY_STORE_KEY in infra/aws/search/sources.env names the
# store to copy (empty: the newest finished run under history/build/); its key goes into the copy's SOURCE file.
set -euo pipefail
START=1
[ "${1:-}" != --no-start ] || START=0
EG=/opt/earthgrep
cat >$EG/history-sync-run.sh <<'RUN'
#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=/dev/null
source <(grep -E '^EARTHGREP_STORE=' /opt/earthgrep/.env)
B=${EARTHGREP_STORE%/}
H=/mnt/index/history
REPO=/opt/earthgrep/search/repo
EARTHGREP_HISTORY_STORE_KEY=
# KEY=VALUE lines read as text: a value may hold spaces (EARTHGREP_INDEX_PREFIXES), and `source` would run its second
# word as a command (27 Nov 2026: "index: command not found" stopped the switch before it began)
if [ -f "$REPO/infra/aws/search/sources.env" ]; then
  while IFS='=' read -r k v; do printf -v "$k" '%s' "$v"; done < <(grep -E '^EARTHGREP_[A-Z0-9_]+=' "$REPO/infra/aws/search/sources.env")
fi
log() { echo "$(date -u +%FT%TZ) [history-sync] $*"; }
hot=()
if [ -f "$REPO/src/common/earthgrep/data/hot_countries.txt" ]; then
  mapfile -t hot < <(sed 's/#.*//' "$REPO/src/common/earthgrep/data/hot_countries.txt" | tr -d ' \t\r' |
    grep -E '^[A-Z]{2}$' || true)
fi
only_hot=()   # region files are <CC>.<ext> or <CC>-<subdivision>.<ext>; filters later on the line win
if [ "${#hot[@]}" -gt 0 ]; then
  only_hot=(--exclude '[A-Z][A-Z]-*' --exclude '[A-Z][A-Z].*')
  for c in "${hot[@]}"; do only_hot+=(--include "$c-*" --include "$c.*"); done
fi
hot_list=" ${hot[*]} "
mkdir -p $H
if [ -n "$EARTHGREP_HISTORY_STORE_KEY" ]; then
  KEY=${EARTHGREP_HISTORY_STORE_KEY%/}
  aws s3 ls "$B/$KEY/manifest.json" >/dev/null 2>&1 || { log "no manifest.json under $B/$KEY/"; exit 1; }
else
  run=$(aws s3 ls "$B/history/build/" | awk '/PRE 20/{print $2}' | tr -d / | sort | while read -r r; do
    aws s3 ls "$B/history/build/$r/DONE" >/dev/null 2>&1 && aws s3 ls "$B/history/build/$r/store/manifest.json" \
      >/dev/null 2>&1 && echo "$r"
  done | tail -1)
  [ -n "$run" ] || { log "no finished change store under $B/history/build/"; exit 0; }
  KEY=history/build/$run/store
fi
SRC=$B/$KEY
id=$(aws s3 cp --quiet "$SRC/manifest.json" - | sed -n 's/.*"build_id": *"\([^"]*\)".*/\1/p' | head -1)
[ -n "$id" ] || { log "no build_id in $SRC/manifest.json"; exit 1; }
if [ -f "$H/$id/manifest.json" ] && [ "$(readlink "$H/current" 2>/dev/null)" = "$id" ]; then
  log "change store $id already in place"
  exit 0
fi
removed=0
for d in "$H"/* "$H"/.[!.]*; do   # older stores and half copies: the disk has room for one store only
  [ -e "$d" ] || continue
  case $(basename "$d") in "$id" | ".$id") ;; *) log "removing $d"; rm -rf "$d"; removed=1 ;; esac
done
if [ "$removed" = 1 ]; then
  # The running search service still memory-maps the old store's files: deleted, but df counts them as used until
  # it stops mapping them (a restart of search). The room check below may fail for that reason alone.
  log "old store files removed; their space is freed only when the search service restarts" \
    "(cd /opt/earthgrep/search/repo && docker compose restart search)"
fi
# Room: the store, plus what the others on the NVMe may still grow into while the copy runs for hours: the S3 mirror
# up to its cap (EARTHGREP_MIRROR_MAX_GB in infra/compose/aws-search.yml, minus what it holds now), the change
# store's scope grids (~30 GB, 4 bytes per store row, built by search after the store loads) and 20 GB spare.
GB=$((1000 ** 3))
mirror_gb=$(sed -n 's/.*EARTHGREP_MIRROR_MAX_GB: *"\([0-9]*\)".*/\1/p' \
  /opt/earthgrep/search/repo/infra/compose/aws-search.yml 2>/dev/null | head -1 || true)
mirror_gb=${mirror_gb:-200}
mirror_now=$(du -sB1 /mnt/index/.remote 2>/dev/null | cut -f1 || true)   # allocated bytes (the mirror files are sparse)
mirror_left=$((mirror_gb * GB - ${mirror_now:-0}))
[ "$mirror_left" -gt 0 ] || mirror_left=0
grids_now=$(du -sB1 /mnt/index/.scopes/history 2>/dev/null | cut -f1 || true)
grids_left=$((30 * GB - ${grids_now:-0}))
[ "$grids_left" -gt 0 ] || grids_left=0
reserve=$((mirror_left + grids_left + 20 * GB))
# bytes that are copied: every file but the cold regions' (a region file whose country is not hot)
need=$(aws s3 ls --recursive "$SRC/" | awk -v hot="$hot_list" '{n = $4; sub(/.*\//, "", n)
  if (hot != "  " && n ~ /^[A-Z][A-Z][-.]/ && index(hot, " " substr(n, 1, 2) " ") == 0) next; s += $3}
  END {printf "%d", s}')
have=$(($(df --output=avail -B1 /mnt/index | tail -1) + $(du -sb "$H/.$id" 2>/dev/null | cut -f1 || echo 0)))
if [ "$have" -lt $((need + reserve)) ]; then
  log "not enough room on /mnt/index: store $((need / GB)) GB, free $((have / GB)) GB; keeps $((reserve / GB)) GB" \
    "for the S3 mirror ($((mirror_left / GB)) GB more up to its cap), scope grids ($((grids_left / GB)) GB) and 20 GB" \
    "spare; retrying in 10 min"
  # deleted store files a process (the search service) still maps: their space comes back only when it restarts
  held=$(grep -l '/mnt/index/history/.* (deleted)$' /proc/[0-9]*/maps 2>/dev/null | wc -l || true)
  if [ "${held:-0}" -gt 0 ]; then
    log "$held process(es) still map deleted change-store files, so df does not count them as free: restart search" \
      "(cd /opt/earthgrep/search/repo && docker compose restart search)"
  fi
  exit 1
fi
log "copying $id ($((need / 1000 ** 3)) GB, the ${#hot[@]} hot countries' regions) from $SRC"
aws configure set default.s3.max_concurrent_requests 64
t0=$(date +%s)
aws s3 sync --only-show-errors "${only_hot[@]}" "$SRC/" "$H/.$id/"
got=$(du -sb "$H/.$id" | cut -f1)
[ "$got" -ge "$need" ] || { log "copy incomplete: $got of $need bytes"; exit 1; }
echo "$KEY" >"$H/.$id/SOURCE"   # where the cold regions' files are (earthgrep_search.history.store)
mv "$H/.$id" "$H/$id"
ln -sfn "$id" "$H/current"
log "change store $id ready ($(( ($(date +%s) - t0) / 60 )) min)"
RUN
chmod 755 $EG/history-sync-run.sh
cat >/etc/systemd/system/history-sync.service <<'UNIT'
[Unit]
Description=Earthgrep: copy the change store from S3 to /mnt/index/history
After=index-sync.service network-online.target
Wants=network-online.target
# retry for ever (a failed S3 copy, no room yet): no start rate limit
StartLimitIntervalSec=0

[Service]
Type=oneshot
ExecStart=/opt/earthgrep/history-sync-run.sh
# a failed copy (network, S3) or a failed room check is retried; `aws s3 sync` resumes into /mnt/index/history/.<id>/
Restart=on-failure
RestartSec=10min
Nice=10
IOSchedulingClass=idle
TimeoutStartSec=6h

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable -q history-sync.service
if [ "$START" = 1 ]; then
  systemctl start --no-block history-sync.service
  echo "history-sync started (journalctl -u history-sync -f)"
fi
