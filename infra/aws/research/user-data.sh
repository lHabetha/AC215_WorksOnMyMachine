#!/bin/bash
# EC2 user data of the research VM (infra/aws/research.py fills in the @...@ values). Runs once, at the first boot:
# tools (git, tmux, build tools, AWS CLI v2, uv), the 12 h idle auto-stop, a short note in ~ubuntu. No secrets here.
set -euo pipefail
mkdir -p /var/log/earthgrep
exec > >(tee -a /var/log/earthgrep/user-data.log) 2>&1
echo "$(date -u +%FT%TZ) user-data start"

cat >/etc/earthgrep-research.env <<ENV
AWS_REGION=@AWS_REGION@
AWS_DEFAULT_REGION=@AWS_REGION@
EARTHGREP_DATA_BUCKET=@DATA_BUCKET@
IDLE_HOURS=@IDLE_HOURS@
ENV
printf 'set -a; . /etc/earthgrep-research.env; set +a\n' >/etc/profile.d/earthgrep-research.sh

export DEBIAN_FRONTEND=noninteractive
apt-get -q -y -o DPkg::Lock::Timeout=600 update
apt-get -q -y -o DPkg::Lock::Timeout=600 install ca-certificates curl git unzip jq tmux htop build-essential \
  python3-venv python3-dev
if ! command -v aws >/dev/null; then
  curl -fsSL https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip -o /tmp/awscli.zip
  unzip -q /tmp/awscli.zip -d /tmp && /tmp/aws/install && rm -rf /tmp/aws /tmp/awscli.zip
fi
sudo -iu ubuntu bash -c 'curl -LsSf https://astral.sh/uv/install.sh | sh'

# SSM shell sessions start as ssm-user: give it the same tools and a quick way to become ubuntu.
echo 'ssm-user ALL=(ALL) NOPASSWD:ALL' >/etc/sudoers.d/ssm-user && chmod 440 /etc/sudoers.d/ssm-user

cat >/usr/local/bin/eg-idle-stop <<'IDLE'
@IDLE_STOP_SH@
IDLE
chmod 755 /usr/local/bin/eg-idle-stop
cat >/etc/systemd/system/eg-idle-stop.service <<'UNIT'
[Unit]
Description=Stop the research VM after IDLE_HOURS without work (infra/aws/research/idle-stop.sh)

[Service]
Type=oneshot
ExecStart=/usr/local/bin/eg-idle-stop
UNIT
cat >/etc/systemd/system/eg-idle-stop.timer <<'UNIT'
[Unit]
Description=Idle check every minute

[Timer]
OnBootSec=2min
OnUnitActiveSec=1min

[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now eg-idle-stop.timer

cat >/home/ubuntu/EARTHGREP.txt <<'NOTE'
Earthgrep research VM. Data: aws s3 ls s3://@DATA_BUCKET@/index/  (read-only; you may write s3://@DATA_BUCKET@/research/)
Raw AlphaEarth COGs: https://data.source.coop/tge-labs/aef/v1/annual/ (public HTTPS, range reads).
Stops itself after @IDLE_HOURS@ h without CPU load or network traffic. Disk (300 GB) survives stops.
Guide: infra/aws/research/README.md in the repo.
NOTE
chown ubuntu:ubuntu /home/ubuntu/EARTHGREP.txt
echo "$(date -u +%FT%TZ) user-data done"
