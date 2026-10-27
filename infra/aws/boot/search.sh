#!/usr/bin/env bash
# Search box first boot (cloud-init user data, rendered by infra/aws/search.py). Safe to re-run over SSM:
#   sudo /opt/earthgrep/boot/search.sh
# Formats the 7.5 TB instance-store NVMe at /mnt/index, installs Docker, writes the search token into a root-only
# .env, and installs index-sync.service, which refills the NVMe from S3 at every boot (instance store is empty after
# a stop/start). The search service itself is deployed over SSM (see infra/aws/README.md).
set -euo pipefail
exec > >(tee -a /var/log/earthgrep-boot.log) 2>&1
echo "$(date -u +%FT%TZ) search boot start"

DATA_BUCKET='${data_bucket}'
CURRENT_YEAR='${current_year}'
SEARCH_IP='${search_ip}'
REGION='${region}'

mkdir -p /opt/earthgrep/boot
cp -f "$0" /opt/earthgrep/boot/search.sh 2>/dev/null || true

dnf install -y -q docker git xfsprogs mdadm
systemctl enable --now docker
mkdir -p /usr/local/lib/docker/cli-plugins
if [ ! -x /usr/local/lib/docker/cli-plugins/docker-compose ]; then
  curl -fsSL -o /usr/local/lib/docker/cli-plugins/docker-compose \
    https://github.com/docker/compose/releases/download/v2.39.4/docker-compose-linux-x86_64
  chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
fi
aws configure set default.s3.preferred_transfer_client crt

# Instance store: every NVMe disk that is not EBS. One disk on i7ie.3xlarge; RAID 0 if a larger size has several.
cat >/opt/earthgrep/mount-nvme.sh <<'MOUNT'
#!/usr/bin/env bash
set -euo pipefail
mountpoint -q /mnt/index && exit 0
mapfile -t disks < <(ls /dev/disk/by-id/nvme-Amazon_EC2_NVMe_Instance_Storage_* 2>/dev/null | grep -v -- '-ns-' |
  xargs -r -n1 readlink -f | sort -u)
[ "${#disks[@]}" -gt 0 ] || { echo "no instance-store disks" >&2; exit 1; }
if [ "${#disks[@]}" -eq 1 ]; then dev=${disks[0]}; else
  dev=/dev/md0
  [ -e $dev ] || mdadm --create $dev --run --level=0 --raid-devices="${#disks[@]}" "${disks[@]}"
fi
blkid "$dev" >/dev/null || mkfs.xfs -q -f -L egindex "$dev"
mkdir -p /mnt/index
mount -o noatime "$dev" /mnt/index
MOUNT
chmod 755 /opt/earthgrep/mount-nvme.sh

# Newest build of each layer the box keeps locally: l40-<current year> and l320-<every year>. A build counts once its
# manifest.json exists. Older 40 m years stay in S3 and are read on demand.
cat >/opt/earthgrep/index-sync.sh <<SYNC
#!/usr/bin/env bash
set -euo pipefail
/opt/earthgrep/mount-nvme.sh
rm -f /mnt/index/READY
layers=\$(aws s3 ls "s3://$DATA_BUCKET/index/" | awk '{print \$2}' | tr -d / | grep -E "^(l40-$CURRENT_YEAR|l320-[0-9]{4})\$" || true)
for layer in \$layers; do
  build=\$(aws s3 ls "s3://$DATA_BUCKET/index/\$layer/" | awk '{print \$2}' | tr -d / | sort | while read -r b; do
    aws s3 ls "s3://$DATA_BUCKET/index/\$layer/\$b/manifest.json" >/dev/null && echo "\$b"; done | tail -1)
  [ -n "\$build" ] || { echo "\$layer: no finished build"; continue; }
  echo "\$(date -u +%FT%TZ) sync \$layer/\$build"
  aws s3 sync --only-show-errors "s3://$DATA_BUCKET/index/\$layer/\$build/" "/mnt/index/\$layer/\$build/"
done
date -u +%FT%TZ >/mnt/index/READY
echo "\$(date -u +%FT%TZ) index ready: \$(du -sh /mnt/index | cut -f1)"
SYNC
chmod 755 /opt/earthgrep/index-sync.sh
cat >/etc/systemd/system/index-sync.service <<'UNIT'
[Unit]
Description=Earthgrep: mount instance-store NVMe and copy the index from S3
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/opt/earthgrep/index-sync.sh
TimeoutStartSec=4h
[Install]
WantedBy=multi-user.target
UNIT

secret() { aws secretsmanager get-secret-value --region "$REGION" --secret-id "$1" --query SecretString --output text; }
umask 077
{
  echo "SEARCH_INTERNAL_TOKEN=$(secret earthgrep/shared/SEARCH_INTERNAL_TOKEN)"
  echo "SEARCH_IP=$SEARCH_IP"
  echo "EARTHGREP_STORE=s3://$DATA_BUCKET"
  echo "EARTHGREP_INDEX_DIR=/mnt/index"
  echo "EARTHGREP_CURRENT_YEAR=$CURRENT_YEAR"
} >/opt/earthgrep/.env
umask 022

systemctl daemon-reload
systemctl enable index-sync.service
systemctl start --no-block index-sync.service
echo "$(date -u +%FT%TZ) search boot done (index sync running: journalctl -u index-sync -f)"
