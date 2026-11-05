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
for d in "$H"/* "$H"/.[!.]*; do   # older stores and half copies: the disk has room for one store only
  [ -e "$d" ] || continue
  case $(basename "$d") in "$id" | ".$id") ;; *) log "removing $d"; rm -rf "$d" ;; esac
done
need=$(aws s3 ls --recursive --summarize "$SRC/" | awk '/Total Size/{print $3}')
have=$(($(df --output=avail -B1 /mnt/index | tail -1) + $(du -sb "$H/.$id" 2>/dev/null | cut -f1 || echo 0)))
if [ "$have" -lt $((need + 100 * 1000 ** 3)) ]; then
  log "not enough room on /mnt/index: store $((need / 1000 ** 3)) GB, free $((have / 1000 ** 3)) GB (keeps 100 GB spare)"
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

[Service]
Type=oneshot
ExecStart=/opt/earthgrep/history-sync-run.sh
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
