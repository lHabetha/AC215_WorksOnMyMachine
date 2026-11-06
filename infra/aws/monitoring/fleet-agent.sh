#!/usr/bin/env bash
# Every Earthgrep VM (tag Project=earthgrep), daily and on first boot, via the SSM State Manager association
# eg-cloudwatch-agent (infra/aws/monitoring.py). Installs the Amazon CloudWatch agent if missing (Amazon Linux 2023:
# dnf; Ubuntu: AWS's .deb) and loads the config in SSM parameter AmazonCloudWatch-earthgrep
# (monitoring/cloudwatch-agent.json: RAM used %, disk used % and size per drive). Idempotent; changes nothing else.
# https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/install-CloudWatch-Agent-commandline-fleet.html
set -euo pipefail
ctl=/opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl
if [ ! -x "$ctl" ]; then
  if command -v dnf >/dev/null; then
    dnf install -y -q amazon-cloudwatch-agent
  elif command -v dpkg >/dev/null; then
    tmp=$(mktemp -d)
    curl -fsSL --max-time 180 -o "$tmp/cwa.deb" \
      "https://amazoncloudwatch-agent-us-west-2.s3.us-west-2.amazonaws.com/ubuntu/$(dpkg --print-architecture)/latest/amazon-cloudwatch-agent.deb"
    dpkg -i -E "$tmp/cwa.deb"
    rm -rf "$tmp"
  else
    echo "eg-cloudwatch-agent: unsupported OS" >&2
    exit 1
  fi
fi
# Low priority and capped, so it never competes with search, Postgres or the app.
mkdir -p /etc/systemd/system/amazon-cloudwatch-agent.service.d
printf '[Service]\nNice=10\nCPUQuota=10%%\nMemoryMax=200M\n' \
  >/etc/systemd/system/amazon-cloudwatch-agent.service.d/earthgrep.conf
systemctl daemon-reload
"$ctl" -a fetch-config -m ec2 -s -c ssm:AmazonCloudWatch-earthgrep
"$ctl" -a status
