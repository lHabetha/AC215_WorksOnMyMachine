# eg-core boot (GCE startup-script = vm/common.sh + this file, see create.sh). Runs as root at every boot:
#   1. Docker, deploy key, .env defaults (common.sh)
#   2. local NVMe SSDs -> RAID0 /dev/md/egindex -> ext4 on /mnt/index (empty again after every stop)
#   3. start Redis, Postgres, backups and the search gate (search reports "loading")
#   4. copy the newest index build gs://$BUCKET/index/$LAYER/<build_id>/ -> /mnt/index/$LAYER/<build_id>/, check
#      sizes against manifest.json and the sha256 of a few files, write /mnt/index/READY (= build id)
#   5. start index + search
# Pin a build with EARTHGREP_INDEX_BUILD=<build_id> in /opt/earthgrep/.env; otherwise the newest manifest wins.

BUCKET=earthgrep-dev-layers
INDEX_MNT=/mnt/index

# The array may come back under another name: udev auto-assembles it at boot as /dev/md/egindex_0 when the homehost
# does not match. Never create over existing members; mkfs only an array created in this run.
find_md() { ls -d /dev/md/egindex /dev/md/egindex_* 2>/dev/null | head -n 1; }
setup_raid() {
  local md devs created=0
  mkdir -p "$INDEX_MNT"
  mountpoint -q "$INDEX_MNT" && return 0
  md=$(find_md)
  if [ -z "$md" ]; then mdadm --assemble --scan >/dev/null 2>&1; udevadm settle; md=$(find_md); fi
  if [ -z "$md" ]; then
    devs=(/dev/disk/by-id/google-local-nvme-ssd-*)
    [ -e "${devs[0]}" ] || { log "ERROR: no local NVMe SSDs found"; return 1; }
    log "creating RAID0 over ${#devs[@]} local SSDs: ${devs[*]}"
    md=/dev/md/egindex
    # --run answers mdadm's questions; no `yes |` (with pipefail its SIGPIPE status fails the step)
    mdadm --create $md --name=egindex --level=0 --raid-devices=${#devs[@]} --force --run "${devs[@]}" </dev/null || return 1
    udevadm settle
    created=1
  fi
  if ! blkid -s TYPE -o value "$md" | grep -q ext4; then
    # Only on an array made just now (empty local SSD after a stop); never on an assembled one.
    [ $created = 1 ] || { log "ERROR: $md has no ext4 but was not just created; refusing mkfs"; return 1; }
    log "mkfs.ext4 on $md"
    mkfs.ext4 -F -q -m 0 -T largefile4 -L egindex "$md" || return 1   # few, large files: small inode tables
  fi
  mount -o noatime "$md" "$INDEX_MNT" || return 1
  log "mounted $md on $INDEX_MNT: $(df -h --output=size,avail "$INDEX_MNT" | tail -1)"
}

newest_build() {
  local layer=$1 pinned
  pinned=$(env_get EARTHGREP_INDEX_BUILD)
  if [ -n "$pinned" ]; then echo "$pinned"; return; fi
  # Build ids end in a UTC timestamp (…-20261019T2342Z); a build is complete once its manifest exists.
  gcloud storage ls "gs://$BUCKET/index/$layer/*/manifest.json" |
    sed -E 's#.*/([^/]+)/manifest.json$#\1#' | awk -F- '{print $NF" "$0}' | sort | tail -1 | cut -d' ' -f2
}

# Sizes of every file vs the manifest + sha256 of the centroids and a few small regions (whole-file hashes of all
# 386 GB would take longer than the copy itself).
verify_build() {
  local dir=$1
  python3 - "$dir" <<'PY'
import hashlib, json, os, sys
d = sys.argv[1]
m = json.load(open(os.path.join(d, "manifest.json")))
bad = []
for region, r in m["regions"].items():
    for ext, key in ((".bin", "bin_bytes"), (".offsets", "offsets_bytes")):
        p = os.path.join(d, region + ext)
        if not os.path.exists(p) or os.path.getsize(p) != r[key]:
            bad.append(f"size {region}{ext}")
checked = []
for name in ("centroids.f32", "US-DC.bin", "US-DC.offsets", "US-RI.bin", "US-RI.offsets", "US-MA.bin"):
    want = m["sha256"].get(name)
    if want is None:
        continue
    h = hashlib.sha256()
    with open(os.path.join(d, name), "rb") as f:
        for chunk in iter(lambda: f.read(1 << 24), b""):
            h.update(chunk)
    (checked if h.hexdigest() == want else bad).append(name)
print(json.dumps({"files_size_checked": 2 * len(m["regions"]), "sha256_ok": checked, "bad": bad}))
sys.exit(1 if bad else 0)
PY
}

copy_index() {
  local layer build src dst t0 t1 bytes secs
  layer=$(env_get EARTHGREP_LAYER); layer=${layer:-l40-2024}
  build=$(newest_build "$layer")
  [ -n "$build" ] || { log "ERROR: no index build found under gs://$BUCKET/index/$layer/"; return 1; }
  if [ "$(cat "$INDEX_MNT/READY" 2>/dev/null)" = "$build" ]; then
    log "index $build already on $INDEX_MNT"
    return 0
  fi
  rm -f "$INDEX_MNT/READY"
  # Only one build fits on the local SSDs: drop any other build first.
  find "$INDEX_MNT/$layer" -mindepth 1 -maxdepth 1 -type d ! -name "$build" -exec rm -rf {} + 2>/dev/null
  src="gs://$BUCKET/index/$layer/$build"
  dst="$INDEX_MNT/$layer/$build"
  mkdir -p "$dst"
  log "index copy start: $src -> $dst"
  t0=$(date +%s.%N)
  gcloud storage rsync --recursive --no-user-output-enabled "$src" "$dst" || { log "ERROR: index copy failed"; return 1; }
  t1=$(date +%s.%N)
  bytes=$(du -sb "$dst" | cut -f1)
  secs=$(awk -v a="$t0" -v b="$t1" 'BEGIN {printf "%.1f", b - a}')
  log "index copy done: $bytes bytes in ${secs}s"
  local check
  check=$(verify_build "$dst") || { log "ERROR: index verification failed: $check"; return 1; }
  ln -sfn "$build" "$INDEX_MNT/$layer/current"
  printf '{"at": "%s", "vm": "%s", "build_id": "%s", "bytes": %s, "seconds": %.1f, "MBps": %.0f, "verify": %s}\n' \
    "$(date -u +%FT%TZ)" "$VM_NAME" "$build" "$bytes" "$secs" "$(awk -v b="$bytes" -v s="$secs" 'BEGIN {print b / s / 1e6}')" "$check" \
    | tee -a /var/log/earthgrep/index-copy.jsonl
  echo "$build" >"$INDEX_MNT/READY"
}

common_boot
env_set CORE_INTERNAL_IP "$INTERNAL_IP"
setup_raid || log "ERROR: RAID/mount failed; search stays in loading state"
if repo_ready; then "$REPO_DIR/infra/gcp/vm/deploy-vm.sh" --boot || log "deploy-vm --boot failed (secrets missing?)"; fi
if mountpoint -q "$INDEX_MNT"; then copy_index; fi
# --boot, not --up: Docker restarted index/search before the RAID was mounted, so their bind mounts are stale.
if repo_ready && [ -f "$INDEX_MNT/READY" ]; then "$REPO_DIR/infra/gcp/vm/deploy-vm.sh" --boot; fi
repo_ready || log "repo not cloned yet: add the deploy key in GitHub, then run infra/gcp/deploy.sh $VM_NAME"
log "startup done"
