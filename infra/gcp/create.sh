#!/usr/bin/env bash
# Create the serving VMs (idempotent: existing VMs only get their startup script refreshed).
#   infra/gcp/create.sh                 eg-core, eg-app-1, eg-app-2
#   infra/gcp/create.sh eg-app-3        one more App VM (then add it to EG_APP_HOSTS on eg-core, see infra/README.md)
# Run iam.sh and firewall.sh first. On-demand (no Spot): the Core VM holds the only copy of the live index.
set -euo pipefail
source "$(dirname "$0")/config.sh"

VMS=("$@")
[ ${#VMS[@]} -gt 0 ] || VMS=("$CORE_VM" "${APP_VMS[@]}")

startup_file() {  # vm/common.sh + startup-<role>.sh -> one metadata script
  local f
  f=$(mktemp)
  cat "$INFRA_GCP_DIR/vm/common.sh" "$INFRA_GCP_DIR/startup-$1.sh" >"$f"
  echo "$f"
}

for vm in "${VMS[@]}"; do
  case "$vm" in
    eg-core) role=core ;;
    eg-app-* | eg-worker-*) role=app ;;
    *) echo "unknown VM name $vm (eg-core, eg-app-N, eg-worker-N)" >&2; exit 2 ;;
  esac
  script=$(startup_file $role)
  if gc compute instances describe "$vm" --zone "$ZONE" >/dev/null 2>&1; then
    gc compute instances add-metadata "$vm" --zone "$ZONE" --metadata-from-file startup-script="$script"
    echo "exists: $vm (startup script refreshed; it runs at the next boot)"
    continue
  fi
  common=(--zone "$ZONE" --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud
    --boot-disk-type pd-balanced --provisioning-model STANDARD --scopes cloud-platform
    --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring
    --metadata-from-file startup-script="$script")
  if [ $role = core ]; then
    gc compute instances create "$vm" "${common[@]}" --machine-type n2d-standard-8 --boot-disk-size 100GB \
      --local-ssd interface=NVME --local-ssd interface=NVME \
      --tags eg-core --service-account "$CORE_SA" --labels earthgrep=serving,role=core
  else
    gc compute instances create "$vm" "${common[@]}" --machine-type e2-standard-2 --boot-disk-size 20GB \
      --tags eg-app --service-account "$APP_SA" --labels earthgrep=serving,role=app
  fi
  rm -f "$script"
done

gc compute instances list --filter "labels.earthgrep=serving" \
  --format "table(name,zone.basename(),machineType.basename(),status,networkInterfaces[0].networkIP,networkInterfaces[0].accessConfigs[0].natIP)"
