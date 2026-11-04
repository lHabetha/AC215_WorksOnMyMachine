#!/usr/bin/env bash
# Runs ON an agent lab VM, as root, at every boot (systemd unit earthgrep-boot, installed by user-data.sh). Idempotent:
# Docker, then the lab stack exactly as it ran before (newest main on the very first boot). Secrets are re-read, so a
# reboot also applies rotated secrets.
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
  usermod -aG docker ubuntu
fi
want='{"log-driver": "json-file", "log-opts": {"max-size": "20m", "max-file": "5"}}'
if [ "$(cat /etc/docker/daemon.json 2>/dev/null)" != "$want" ]; then
  echo "$want" >/etc/docker/daemon.json
  systemctl restart docker
fi
systemctl enable --now docker >/dev/null 2>&1

"$EG/bin/deploy-lab.sh" --boot
status=$?
log "done (status $status)"
exit $status
