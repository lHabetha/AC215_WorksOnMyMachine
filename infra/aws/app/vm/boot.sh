#!/usr/bin/env bash
# Runs ON an AWS App VM, as root, at every boot (systemd unit earthgrep-boot, installed by user-data.sh). Idempotent:
# Docker, then both stacks exactly as they ran before the reboot (dev: newest main on the very first boot; app: its
# release or the "under development" page), then the Cloudflare tunnel. Secrets are re-read, so a reboot also applies
# rotated secrets. The scripts run from /opt/earthgrep/bin (the commit last deployed to dev, see deploy.sh).
set -uo pipefail
EG=/opt/earthgrep
log() { echo "$(date -u +%FT%TZ) [boot] $*"; }
log "start"

if ! docker compose version >/dev/null 2>&1; then
  log "installing Docker (official apt repo)"
  apt="apt-get -q -y -o DPkg::Lock::Timeout=600"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    >/etc/apt/sources.list.d/docker.list
  $apt update && $apt install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
want='{"log-driver": "json-file", "log-opts": {"max-size": "20m", "max-file": "5"}}'
if [ "$(cat /etc/docker/daemon.json 2>/dev/null)" != "$want" ]; then
  echo "$want" >/etc/docker/daemon.json
  systemctl restart docker
fi
systemctl enable --now docker >/dev/null 2>&1

status=0
if [ -s "$EG/dev/DEPLOYED" ]; then
  "$EG/bin/deploy-stack.sh" dev --boot || status=1
else
  "$EG/bin/deploy-stack.sh" dev origin/main || status=1
fi
"$EG/bin/deploy-stack.sh" app --boot || status=1

# Tunnel (infra/compose/tunnel.yml, owned by the Cloudflare/keys thread): one connector for both hostnames.
cd "$EG/tools"
if infra/aws/fetch-secrets.sh "$EG/tunnel.env" shared/CLOUDFLARE_TUNNEL_TOKEN && grep -q '^CLOUDFLARE_TUNNEL_TOKEN=.' "$EG/tunnel.env"; then
  docker compose -p tunnel -f infra/compose/tunnel.yml --env-file "$EG/tunnel.env" up -d || status=1
else
  log "no tunnel token yet: tunnel not started"
fi
log "done (status $status)"
exit $status
