#!/usr/bin/env bash
# Generate the shared random secrets once and copy them VM -> VM over IAP SSH, never printing them.
#   POSTGRES_PASSWORD, REDIS_PASSWORD, SEARCH_INTERNAL_TOKEN: made on eg-core, copied to every App VM.
#   EARTHGREP_SESSION_SECRET: made on the first App VM, copied to the others (any App VM accepts any cookie).
# Safe to re-run (existing values are kept); run it again after adding an App VM.
#   infra/gcp/init-secrets.sh [APP_VM...]      (default: the App VMs in config.sh)
set -euo pipefail
source "$(dirname "$0")/config.sh"
APPS=("$@")
[ ${#APPS[@]} -gt 0 ] || APPS=("${APP_VMS[@]}")
SS=/opt/earthgrep/set-secret.sh

copy() {  # copy KEY from VM $1 to VM $2; the value only travels through this pipe
  on_vm "$1" "sudo $SS --get $3" | on_vm "$2" "sudo $SS --stdin $3"
}

on_vm "$CORE_VM" "sudo $SS --generate POSTGRES_PASSWORD REDIS_PASSWORD SEARCH_INTERNAL_TOKEN"
on_vm "${APP_VMS[0]}" "sudo $SS --generate EARTHGREP_SESSION_SECRET"
for app in "${APPS[@]}"; do
  for k in POSTGRES_PASSWORD REDIS_PASSWORD SEARCH_INTERNAL_TOKEN; do copy "$CORE_VM" "$app" "$k"; done
  [ "$app" = "${APP_VMS[0]}" ] || copy "${APP_VMS[0]}" "$app" EARTHGREP_SESSION_SECRET
done
for vm in "$CORE_VM" "${APPS[@]}"; do echo "== $vm"; on_vm "$vm" "sudo $SS --status"; done
