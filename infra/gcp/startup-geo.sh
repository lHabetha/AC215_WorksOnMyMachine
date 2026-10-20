# eg-geo boot (GCE startup-script = vm/common.sh + this file, see create.sh). Runs as root at every boot:
#   1. Docker, deploy key, .env defaults (common.sh)
#   2. persistent data disk eg-geo-data -> ext4 on /mnt/geo (mkfs only if the disk has no filesystem; fstab by UUID)
#   3. start the `geo` profile (PostGIS, data in /mnt/geo/pg) once the repo is cloned
# The OpenStreetMap import itself is a manual, one-off job: infra/geo/import.sh (docs/ms2/geo.md).

GEO_MNT=/mnt/geo
GEO_DEV=/dev/disk/by-id/google-eg-geo-data

setup_geo_disk() {
  local uuid
  mkdir -p "$GEO_MNT"
  mountpoint -q "$GEO_MNT" && return 0
  [ -e "$GEO_DEV" ] || { log "ERROR: data disk $GEO_DEV not attached"; return 1; }
  if [ -z "$(blkid -s TYPE -o value "$GEO_DEV")" ]; then
    # wipefs -n lists any signature (partition table, LVM, ...): format only a disk that is truly empty.
    if [ -n "$(wipefs -n "$GEO_DEV" 2>/dev/null | tail -n +2)" ]; then
      log "ERROR: $GEO_DEV has no filesystem but carries signatures; refusing mkfs"
      return 1
    fi
    log "mkfs.ext4 on empty $GEO_DEV"
    mkfs.ext4 -q -m 0 -E lazy_itable_init=0,lazy_journal_init=0,discard -L eggeo "$GEO_DEV" || return 1
  fi
  uuid=$(blkid -s UUID -o value "$GEO_DEV")
  grep -q "UUID=$uuid " /etc/fstab ||
    echo "UUID=$uuid $GEO_MNT ext4 discard,defaults,noatime,nofail 0 2" >>/etc/fstab
  mount "$GEO_MNT" || return 1
  log "mounted $GEO_DEV on $GEO_MNT: $(df -h --output=size,avail "$GEO_MNT" | tail -1)"
}

common_boot
setup_geo_disk || log "ERROR: data disk mount failed; PostGIS not started"
if repo_ready && mountpoint -q "$GEO_MNT"; then
  "$REPO_DIR/infra/gcp/vm/deploy-vm.sh" --boot || log "deploy-vm --boot failed"
fi
repo_ready || log "repo not cloned yet: add the deploy key in GitHub, then run infra/gcp/deploy.sh $VM_NAME"
log "startup done"
