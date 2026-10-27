#!/bin/bash
# EC2 user data (launch.sh fills @BUCKET@, @RUN@, @MAX_HOURS@). Runs once as root at first boot:
# watchdog, NVMe instance store at /mnt/nvme, tools, code from S3, uv env, then vm/run.sh as ubuntu.
set -euxo pipefail
exec > >(tee -a /var/log/eg-bootstrap.log) 2>&1

BUCKET=@BUCKET@
RUN=@RUN@
MAX_HOURS=@MAX_HOURS@
CHAIN=@CHAIN@  # vm/<CHAIN>.sh: run (the full test), s3bench or worldbuild
YEARS="@YEARS@"   # worldbuild only (empty: all)
WBNAME=@WBNAME@   # worldbuild only: S3 prefix for claims, done markers, regions and output

# Hard cap: the instance was launched with shutdown behaviour "terminate", so this ends all billing for it.
shutdown -h +$((MAX_HOURS * 60)) "aws-320m watchdog"

apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get install -yq mdadm xfsprogs fio sysstat jq unzip nvme-cli
snap install aws-cli --classic

# Instance store (not the EBS root): the NVMe devices whose model is "Amazon EC2 NVMe Instance Storage";
# several of them are striped into one RAID0 array.
DEVS=$(nvme list -o json | jq -r '.Devices[] | select(.ModelNumber | test("Instance Storage")) | .DevicePath')
if [[ $(echo "$DEVS" | wc -l) -gt 1 ]]; then
  mdadm --create /dev/md0 --level=0 --raid-devices=$(echo "$DEVS" | wc -l) $DEVS --run
  DEV=/dev/md0
else
  DEV=$DEVS
fi
mkfs.xfs -f "$DEV"
mkdir -p /mnt/nvme
mount -o noatime "$DEV" /mnt/nvme
chown ubuntu:ubuntu /mnt/nvme

sudo -u ubuntu bash -euxo pipefail <<EOF
mkdir -p /mnt/nvme/repo /mnt/nvme/results
aws s3 cp --only-show-errors s3://$BUCKET/aws-320m/$RUN/code.tgz /mnt/nvme/code.tgz
tar -xzf /mnt/nvme/code.tgz -C /mnt/nvme/repo
curl -LsSf https://astral.sh/uv/install.sh | sh
cd /mnt/nvme/repo && ~/.local/bin/uv sync --all-packages --frozen
EOF

systemd-run --unit=eg-run --uid=ubuntu --setenv=HOME=/home/ubuntu \
  --setenv=BUCKET="$BUCKET" --setenv=RUN="$RUN" --setenv=YEARS="$YEARS" --setenv=WBNAME="$WBNAME" \
  --property=LimitNOFILE=1048576 --property=OOMPolicy=continue \
  /bin/bash /mnt/nvme/repo/experiments/aws-320m/vm/$CHAIN.sh
