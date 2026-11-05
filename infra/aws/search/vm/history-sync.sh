#!/usr/bin/env bash
# Runs ON the search box, as root (sent by `infra/aws/search/deploy.sh history` over SSM). Installs and starts
# history-sync.service, which copies the change store (docs/multiyear-change-store.md) onto the instance-store NVMe:
# the newest s3://<data>/history/build/<run>/store/ that has a DONE marker -> /mnt/index/history/<build_id>/, then
# /mnt/index/history/current -> <build_id>. The search service loads it from there (EARTHGREP_HISTORY_DIRS in
# infra/compose/aws-search.yml) and retries every minute until it is there.
# The NVMe is empty after every stop/start, so the unit runs at each boot, after index-sync.service (the index first).
# It is installed by this script, not by the box's user data (changing that through Pulumi would replace the box).
set -euo pipefail
EG=/opt/earthgrep
cat >$EG/history-sync-run.sh <<'RUN'
#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=/dev/null
source <(grep -E '^EARTHGREP_STORE=' /opt/earthgrep/.env)
B=${EARTHGREP_STORE%/}
H=/mnt/index/history
log() { echo "$(date -u +%FT%TZ) [history-sync] $*"; }
mkdir -p $H
run=$(aws s3 ls "$B/history/build/" | awk '/PRE 20/{print $2}' | tr -d / | sort | while read -r r; do
  aws s3 ls "$B/history/build/$r/DONE" >/dev/null 2>&1 && aws s3 ls "$B/history/build/$r/store/manifest.json" \
    >/dev/null 2>&1 && echo "$r"
done | tail -1)
[ -n "$run" ] || { log "no finished change store under $B/history/build/"; exit 0; }
SRC=$B/history/build/$run/store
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
need=$(aws s3 ls --recursive --summarize "$SRC/" | awk '/Total Size/{print $3}')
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
log "copying $id ($((need / 1000 ** 3)) GB) from $SRC"
aws configure set default.s3.max_concurrent_requests 64
t0=$(date +%s)
aws s3 sync --only-show-errors "$SRC/" "$H/.$id/"
got=$(du -sb "$H/.$id" | cut -f1)
[ "$got" -ge "$need" ] || { log "copy incomplete: $got of $need bytes"; exit 1; }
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
systemctl start --no-block history-sync.service
echo "history-sync started (journalctl -u history-sync -f)"
