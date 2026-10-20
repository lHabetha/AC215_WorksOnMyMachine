#!/usr/bin/env bash
# Deploy the repo to ONE VM: git clone/pull (read-only deploy key) + docker compose build + up, over IAP SSH.
#   infra/gcp/deploy.sh eg-app-1               the branch the VM had last (first time: milestone2)
#   infra/gcp/deploy.sh eg-core ms2/search     a pushed branch; it must contain infra/ (merge milestone2 into it)
#   infra/gcp/deploy.sh eg-app-1 --up          no pull, no build: just apply .env changes
# Needs: gcloud config `earthgrep`, IAP SSH access (roles/iap.tunnelResourceAccessor + compute.instanceAdmin.v1).
set -euo pipefail
source "$(dirname "$0")/config.sh"
VM=${1:?usage: deploy.sh VM [BRANCH|--up]}
ARG=${2:-}

if [ "$ARG" = --up ]; then
  on_vm "$VM" "sudo /opt/earthgrep/repo/infra/gcp/vm/deploy-vm.sh --up"
  exit
fi

# Sent over stdin, so it also works before the first clone.
gc compute ssh "$VM" --zone "$ZONE" --tunnel-through-iap --command "sudo bash -s -- '$ARG' '$DEFAULT_BRANCH' '$REPO_SSH'" <<'REMOTE'
set -euo pipefail
cd /opt/earthgrep
BR=${1:-$(cat BRANCH 2>/dev/null || echo "$2")}
[ -d repo/.git ] || git clone -q "$3" repo
git -C repo fetch -q origin "+refs/heads/$BR:refs/remotes/origin/$BR"
git -C repo checkout -q -f -B "$BR" "origin/$BR"
echo "$BR" > BRANCH
echo "$(hostname): $BR @ $(git -C repo log -1 --format='%h %s')"
exec repo/infra/gcp/vm/deploy-vm.sh
REMOTE
