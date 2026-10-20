#!/usr/bin/env bash
# For a human, on a laptop: type a secret ONCE (hidden) and write it into /opt/earthgrep/.env on every App VM, then
# restart what uses it. The value goes over IAP SSH stdin only: not in argv, shell history, logs or git.
#   infra/gcp/set-secret.sh CLOUDFLARE_TUNNEL_TOKEN    Cloudflare dashboard -> tunnel earthgrep-app -> token
#   infra/gcp/set-secret.sh ANTHROPIC_API_KEY          Anthropic Console, workspace earthgrep (key expires 18 Nov 2026)
#   infra/gcp/set-secret.sh EARTHGREP_APP_PASSWORD     the shared app password; only its argon2id hash is stored
#   ... [VM...]                                        other VMs than the App VMs in config.sh
set -euo pipefail
source "$(dirname "$0")/config.sh"
NAME=${1:?usage: set-secret.sh CLOUDFLARE_TUNNEL_TOKEN|ANTHROPIC_API_KEY|EARTHGREP_APP_PASSWORD [VM...]}
shift
VMS=("$@")
[ ${#VMS[@]} -gt 0 ] || VMS=("${APP_VMS[@]}")

IFS= read -r -s -p "$NAME (input hidden): " value; echo
[ -n "$value" ] || { echo "empty, nothing written" >&2; exit 2; }
if [ "$NAME" = EARTHGREP_APP_PASSWORD ]; then
  IFS= read -r -s -p "repeat: " again; echo
  [ "$value" = "$again" ] || { echo "passwords differ, nothing written" >&2; exit 2; }
  remote="--hash-password --stdin"
else
  remote="--stdin $NAME"
fi

for vm in "${VMS[@]}"; do
  printf '%s\n' "$value" | on_vm "$vm" "sudo /opt/earthgrep/set-secret.sh $remote"
  on_vm "$vm" "sudo /opt/earthgrep/repo/infra/gcp/vm/deploy-vm.sh --up" | tail -n 8
done
unset value again
