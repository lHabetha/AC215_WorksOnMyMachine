#!/bin/bash
# EC2 user data of the AWS App VMs (infra/aws/app.py fills in the @...@ values). Runs once, at the first boot: writes
# the VM's settings, installs git + AWS CLI v2, fetches the read-only GitHub deploy key, clones the repo and hands over
# to vm/boot.sh, which a systemd unit then runs at every boot. No secrets in here.
set -euo pipefail
EG=/opt/earthgrep
mkdir -p "$EG/bin" /var/log/earthgrep
exec > >(tee -a /var/log/earthgrep/user-data.log) 2>&1
echo "$(date -u +%FT%TZ) user-data start"

cat >"$EG/vm.env" <<VMENV
AWS_REGION=@AWS_REGION@
EG_DATA_HOST=@EG_DATA_HOST@
EG_SEARCH_HOST=@EG_SEARCH_HOST@
EARTHGREP_STORE=@EARTHGREP_STORE@
VMENV

export DEBIAN_FRONTEND=noninteractive
apt-get -q -y -o DPkg::Lock::Timeout=600 update
apt-get -q -y -o DPkg::Lock::Timeout=600 install ca-certificates curl git unzip python3
if ! command -v aws >/dev/null; then
  curl -fsSL https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip -o /tmp/awscli.zip
  unzip -q /tmp/awscli.zip -d /tmp && /tmp/aws/install && rm -rf /tmp/aws /tmp/awscli.zip
fi

# Read-only deploy key of the (private) repo, stored base64 so it fits on one env line.
install -d -m 700 /root/.ssh
# The VMs may come up in the same `pulumi up` that creates the empty slot: wait until deploy-key.sh has filled it.
until key=$(aws secretsmanager get-secret-value --region @AWS_REGION@ --secret-id earthgrep/shared/GITHUB_DEPLOY_KEY_B64 \
  --query SecretString --output text 2>/dev/null) && [ -n "$key" ]; do
  echo "$(date -u +%FT%TZ) waiting for earthgrep/shared/GITHUB_DEPLOY_KEY_B64 (run infra/aws/app/deploy-key.sh)"
  sleep 60
done
base64 -d <<<"$key" >/root/.ssh/earthgrep_deploy
unset key
chmod 600 /root/.ssh/earthgrep_deploy
printf 'Host github.com\n  IdentityFile /root/.ssh/earthgrep_deploy\n  IdentitiesOnly yes\n' >/root/.ssh/config
# GitHub's published ed25519 host key (SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU).
echo 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl' >/root/.ssh/known_hosts

[ -d "$EG/tools/.git" ] || git clone -q git@github.com:lHabetha/AC215_WorksOnMyMachine.git "$EG/tools"
install -m 755 "$EG"/tools/infra/aws/app/vm/*.sh "$EG/bin/"
cat >/etc/systemd/system/earthgrep-boot.service <<UNIT
[Unit]
Description=Earthgrep App VM boot (Docker, app + dev stacks, tunnel): infra/aws/app/vm/boot.sh
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
ExecStart=$EG/bin/boot.sh
StandardOutput=append:/var/log/earthgrep/boot.log
StandardError=append:/var/log/earthgrep/boot.log
TimeoutStartSec=3600
# Retries until both stacks are up (e.g. while the data box is still being built).
Restart=on-failure
RestartSec=120

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable earthgrep-boot.service
systemctl start --no-block earthgrep-boot.service
echo "$(date -u +%FT%TZ) user-data done; boot.sh runs now and at every boot (/var/log/earthgrep/boot.log)"
