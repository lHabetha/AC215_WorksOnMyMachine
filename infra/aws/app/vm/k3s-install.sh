#!/usr/bin/env bash
# Runs ON an AWS App VM, as root (infra/aws/app/deploy.sh k8s-install sends it to every App VM). Idempotent.
# One k3s cluster over the App VMs (infra/k8s/README.md): the VM at K3S_SERVER_IP (eg-app-1) is the server, every
# other App VM joins it as an agent. Docker and the compose stacks on the VM stay as they are; k3s has its own
# containerd. The join token is earthgrep/shared/K3S_TOKEN (Pulumi, infra/aws/app.py), never printed.
#   k3s-install.sh            install or upgrade to K3S_VERSION; a no-op when that version already runs
#   k3s-install.sh --check    print this node's role and version, change nothing
# Network: kube-proxy (iptables mode) exposes NodePorts on 127.0.0.1 ONLY, in 9000-9099, so a Service is reachable
# exactly like the compose stacks were (127.0.0.1:9001 = dev) and from nowhere else. Traefik and the ServiceLB are
# off (nothing listens on 80/443). The security group eg-app admits only eg-app on 6443, 10250 and 8472/udp.
set -euo pipefail
K3S_VERSION=${K3S_VERSION:-v1.37.2+k3s1}   # pinned; also the version tested in the k3s test cluster (README)
K3S_SERVER_IP=${K3S_SERVER_IP:-10.40.1.21}
EG=${EG_ROOT:-/opt/earthgrep}
log() { echo "$(date -u +%FT%TZ) [k3s-install] $*"; }
# shellcheck source=/dev/null
source "$EG/vm.env"   # AWS_REGION

# This VM's private IP from IMDSv2 (the node IP k3s advertises; the VPC subnet, never the public one).
imds() { curl -fsS --max-time 3 -H "X-aws-ec2-metadata-token: $(curl -fsS --max-time 3 -X PUT \
  http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')" "http://169.254.169.254/latest/meta-data/$1"; }
NODE_IP=${EG_NODE_IP:-$(imds local-ipv4)}
if [ "$NODE_IP" = "$K3S_SERVER_IP" ]; then ROLE=server; else ROLE=agent; fi
HAVE=$(k3s --version 2>/dev/null | awk 'NR==1 {print $3}' || true)

if [ "${1:-}" = --check ]; then
  echo "node $(hostname) $NODE_IP role=$ROLE k3s=${HAVE:-none} service=$(systemctl is-active "k3s$([ $ROLE = agent ] && echo -agent)" 2>/dev/null || true)"
  exit 0
fi

TOKEN=$(aws secretsmanager get-secret-value --region "$AWS_REGION" --secret-id earthgrep/shared/K3S_TOKEN \
  --query SecretString --output text) || { log "ERROR: secret earthgrep/shared/K3S_TOKEN not readable (k8s-pulumi.sh run?)"; exit 1; }
[ -n "$TOKEN" ] || { log "ERROR: earthgrep/shared/K3S_TOKEN is empty"; exit 1; }

# Settings in k3s's config file, not argv: the token never shows up in `ps`. Rewritten every run (0600).
mkdir -p /etc/rancher/k3s
umask 077
{
  echo "token: \"$TOKEN\""
  echo "node-ip: \"$NODE_IP\""
  echo 'kube-proxy-arg: ["proxy-mode=iptables", "nodeport-addresses=127.0.0.1/32"]'
  if [ "$ROLE" = server ]; then
    echo 'disable: ["traefik", "servicelb"]'
    echo 'service-node-port-range: "9000-9099"'
    echo 'write-kubeconfig-mode: "0600"'
    echo "tls-san: [\"$K3S_SERVER_IP\"]"
  else
    echo "server: \"https://$K3S_SERVER_IP:6443\""
  fi
} >/etc/rancher/k3s/config.yaml.new
umask 022
if [ "$HAVE" = "$K3S_VERSION" ] && cmp -s /etc/rancher/k3s/config.yaml.new /etc/rancher/k3s/config.yaml; then
  rm /etc/rancher/k3s/config.yaml.new
  log "k3s $HAVE already runs as $ROLE on $NODE_IP with this config: nothing to do"
else
  mv /etc/rancher/k3s/config.yaml.new /etc/rancher/k3s/config.yaml
  log "installing k3s $K3S_VERSION as $ROLE on $NODE_IP (was: ${HAVE:-none})"
  # The official installer: downloads the binary from GitHub releases and checks its sha256, writes the systemd unit
  # (k3s or k3s-agent) and starts it. Config comes from /etc/rancher/k3s/config.yaml above.
  curl -sfL https://get.k3s.io -o /tmp/k3s-install.sh
  INSTALL_K3S_VERSION=$K3S_VERSION INSTALL_K3S_EXEC=$ROLE sh /tmp/k3s-install.sh
  rm -f /tmp/k3s-install.sh
fi

if [ "$ROLE" = server ]; then
  for _ in $(seq 60); do k3s kubectl get --raw /readyz >/dev/null 2>&1 && break; sleep 5; done
  k3s kubectl get --raw /readyz >/dev/null || { log "ERROR: API server not ready after 5 min"; exit 1; }
  k3s kubectl get nodes -o wide
else
  for _ in $(seq 60); do systemctl is-active -q k3s-agent && break; sleep 5; done
  systemctl is-active -q k3s-agent || { log "ERROR: k3s-agent not active (journalctl -u k3s-agent)"; exit 1; }
  log "agent active; it shows up in \`kubectl get nodes\` on the server"
fi
