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
  python3-venv python3-dev postgresql-client   # psql for the shared OSM database (AGENTS.md)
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

# Index regions on the local disk: eg-fetch (infra/aws/research/fetch.sh), run at every boot by eg-fetch.service for
# the regions in ~ubuntu/earthgrep-regions.txt. The disk survives stops, so only the first run copies much.
install -d -o ubuntu -g ubuntu /data /data/index
cat >/usr/local/bin/eg-fetch <<'FETCH'
@FETCH_SH@
FETCH
chmod 755 /usr/local/bin/eg-fetch
printf '# Regions eg-fetch copies at every boot (names: eg-fetch --list)\nNL\nUS-MA\n' >/home/ubuntu/earthgrep-regions.txt
chown ubuntu:ubuntu /home/ubuntu/earthgrep-regions.txt
cat >/etc/systemd/system/eg-fetch.service <<'UNIT'
[Unit]
Description=Copy the regions in ~ubuntu/earthgrep-regions.txt from the data bucket to /data/index (eg-fetch)
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
User=ubuntu
Environment=HOME=/home/ubuntu
# The agent guide for coding agents on this VM, kept current from the bucket.
ExecStartPre=-/usr/local/bin/aws s3 cp --only-show-errors s3://@DATA_BUCKET@/research/AGENTS.md /home/ubuntu/AGENTS.md
ExecStartPre=-/bin/cp /home/ubuntu/AGENTS.md /home/ubuntu/CLAUDE.md
ExecStart=/usr/local/bin/eg-fetch
StandardOutput=append:/var/log/earthgrep/fetch.log
StandardError=append:/var/log/earthgrep/fetch.log
TimeoutStartSec=2h

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable eg-fetch.service
chmod 777 /var/log/earthgrep  # eg-fetch.service runs as ubuntu
systemctl start --no-block eg-fetch.service

cat >/home/ubuntu/EARTHGREP.txt <<'NOTE'
Earthgrep research VM. Data: aws s3 ls s3://@DATA_BUCKET@/index/  (read-only; you may write s3://@DATA_BUCKET@/research/)
Raw AlphaEarth COGs: https://data.source.coop/tge-labs/aef/v1/annual/ (public HTTPS, range reads).
Stops itself after @IDLE_HOURS@ h without CPU load or network traffic. Disk (300 GB) survives stops.
Local copies: eg-fetch (regions in ~/earthgrep-regions.txt, copied at every boot to /data/index). Log: /var/log/earthgrep/fetch.log
For coding agents: ~/AGENTS.md (= ~/CLAUDE.md). Guide: infra/aws/research/README.md in the repo.
NOTE
chown ubuntu:ubuntu /home/ubuntu/EARTHGREP.txt
echo "$(date -u +%FT%TZ) user-data done"
