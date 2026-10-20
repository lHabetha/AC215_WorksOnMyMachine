#!/bin/bash
# Shared part of the VM startup scripts. create.sh sends `vm/common.sh + startup-<role>.sh` as the GCE metadata
# `startup-script`, which runs as root at EVERY boot. Everything here is idempotent. No secrets in here.
set -uo pipefail
export PATH=$PATH:/snap/bin   # gcloud on Ubuntu GCE images is a snap
export DEBIAN_FRONTEND=noninteractive

EG=/opt/earthgrep
ENV_FILE=$EG/.env
REPO_DIR=$EG/repo
mkdir -p "$EG" /var/log/earthgrep
exec > >(tee -a /var/log/earthgrep/startup.log) 2>&1

log() { echo "$(date -u +%FT%TZ) [earthgrep] $*"; }
md() { curl -fsS -H 'Metadata-Flavor: Google' "http://169.254.169.254/computeMetadata/v1/$1"; }

VM_NAME=$(md instance/name)
INTERNAL_IP=$(md instance/network-interfaces/0/ip)
log "boot: $VM_NAME ($INTERNAL_IP)"

# --- .env helpers (values are written single-quoted, so `$` in a hash is never interpolated by compose) ---
env_get() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | sed -e "s/^'\(.*\)'\$/\1/"; }
env_set() {
  local tmp
  tmp=$(mktemp "$EG/.env.XXXXXX")
  { [ -f "$ENV_FILE" ] && grep -v "^$1=" "$ENV_FILE"; printf "%s='%s'\n" "$1" "$2"; } >"$tmp"
  chmod 600 "$tmp" && mv "$tmp" "$ENV_FILE"
}
env_default() { grep -q "^$1=" "$ENV_FILE" 2>/dev/null || env_set "$1" "$2"; }

install_packages() {
  if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
    log "installing Docker (official apt repo) + mdadm, git, python3-argon2"
    local apt="apt-get -q -y -o DPkg::Lock::Timeout=600"
    $apt update && $apt install ca-certificates curl git mdadm python3-argon2
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
      >/etc/apt/sources.list.d/docker.list
    $apt update && $apt install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  fi
  # No userland proxy: published ports keep the client's source IP (pg_hba.conf matches App VM IPs). Bounded logs.
  local want='{"userland-proxy": false, "log-driver": "json-file", "log-opts": {"max-size": "20m", "max-file": "5"}}'
  if [ "$(cat /etc/docker/daemon.json 2>/dev/null)" != "$want" ]; then
    echo "$want" >/etc/docker/daemon.json
    systemctl restart docker
  fi
  systemctl enable --now docker >/dev/null 2>&1
  # `sudo egc ps`, `sudo egc logs -f api`: docker compose in the checkout, with /opt/earthgrep/.env.
  printf '#!/bin/sh\ncd %s && exec docker compose "$@"\n' "$REPO_DIR" >/usr/local/bin/egc
  chmod 755 /usr/local/bin/egc
}

# Read-only GitHub deploy key, one per VM. Linus adds the public key in GitHub (repo -> Settings -> Deploy keys).
ensure_deploy_key() {
  install -d -m 700 /root/.ssh
  [ -f /root/.ssh/earthgrep_deploy ] ||
    ssh-keygen -q -t ed25519 -N '' -C "$VM_NAME earthgrep deploy key (read-only)" -f /root/.ssh/earthgrep_deploy
  printf 'Host github.com\n  IdentityFile /root/.ssh/earthgrep_deploy\n  IdentitiesOnly yes\n' >/root/.ssh/config
  # GitHub's published ed25519 host key (fingerprint SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU).
  grep -q '^github.com ssh-ed25519 ' /root/.ssh/known_hosts 2>/dev/null ||
    echo 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl' >>/root/.ssh/known_hosts
  cp /root/.ssh/earthgrep_deploy.pub "$EG/deploy_key.pub"
  log "deploy key: $(cat "$EG/deploy_key.pub")"
}

repo_ready() { [ -x "$REPO_DIR/infra/gcp/vm/deploy-vm.sh" ]; }

common_boot() {
  install_packages
  ensure_deploy_key
  touch "$ENV_FILE" && chmod 600 "$ENV_FILE" && chown root:root "$ENV_FILE"
  env_set EG_VM_NAME "$VM_NAME"
}
