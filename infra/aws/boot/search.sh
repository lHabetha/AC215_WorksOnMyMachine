#!/usr/bin/env bash
# Search box first boot (cloud-init user data, rendered by infra/aws/search.py). Safe to re-run over SSM:
#   sudo /opt/earthgrep/boot/search.sh
# Formats the 3.75 TB instance-store NVMe at /mnt/index, installs Docker, writes the search token into a root-only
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
COMPOSE=/usr/local/lib/docker/cli-plugins/docker-compose
# v2.39.4 release .sha256 files; the box is ARM (Graviton) since Dec 2026, x86_64 before
case $(uname -m) in
  aarch64) COMPOSE_SHA256=49082844b87f03cdcd5f5bbef1ba8c9c897b7a2dfb80cea18d61ec8ca6117e0c ;;
  *) COMPOSE_SHA256=7af95166a730b87e172d4fc9aefea8725d3c6c7327d59149267b452114ddb7d4 ;;
esac
if ! echo "$COMPOSE_SHA256  $COMPOSE" | sha256sum -c --status 2>/dev/null; then
  curl -fsSL -o "$COMPOSE.tmp" "https://github.com/docker/compose/releases/download/v2.39.4/docker-compose-linux-$(uname -m)"
  echo "$COMPOSE_SHA256  $COMPOSE.tmp" | sha256sum -c --status || { echo "docker-compose checksum mismatch" >&2; exit 1; }
  chmod +x "$COMPOSE.tmp" && mv "$COMPOSE.tmp" "$COMPOSE"
fi
aws configure set default.s3.preferred_transfer_client crt

# Instance store: every NVMe disk that is not EBS. One disk on im4gn.2xlarge (and the earlier i7ie.3xlarge); RAID 0
# where a size has several.
cat >/opt/earthgrep/mount-nvme.sh <<'MOUNT'
#!/usr/bin/env bash
set -euo pipefail
mountpoint -q /mnt/index && exit 0
mapfile -t disks < <(ls /dev/disk/by-id/nvme-Amazon_EC2_NVMe_Instance_Storage_* 2>/dev/null | grep -v -- '-ns-' |
  xargs -r -n1 readlink -f | sort -u)
[ "${#disks[@]}" -gt 0 ] || { echo "no instance-store disks" >&2; exit 1; }
if [ "${#disks[@]}" -eq 1 ]; then dev=${disks[0]}; else
  # After a reboot the array comes back on its own, often as /dev/md127; after a stop/start the disks are blank.
  dev=$(ls /dev/md[0-9]* 2>/dev/null | head -1 || true)
  [ -n "$dev" ] || { dev=/dev/md0; mdadm --create $dev --run --level=0 --raid-devices="${#disks[@]}" "${disks[@]}"; }
fi
blkid "$dev" >/dev/null || mkfs.xfs -q -f -L egindex "$dev"
mkdir -p /mnt/index
mount -o noatime "$dev" /mnt/index
# S3 mirror and polygon masks, written by the search image (uid 10001)
mkdir -p /mnt/index/.remote /mnt/index/.scopes && chown 10001 /mnt/index/.remote /mnt/index/.scopes
MOUNT
chmod 755 /opt/earthgrep/mount-nvme.sh

# Newest build of each layer the box keeps locally: l40-<current year> and l320-<every year>. A build counts once its
# manifest.json exists. Older 40 m years stay in S3 and are read on demand.
cat >/etc/systemd/system/nvme-mount.service <<'UNIT'
[Unit]
Description=Earthgrep: mount the instance-store NVMe at /mnt/index
Before=docker.service index-sync.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/opt/earthgrep/mount-nvme.sh
[Install]
WantedBy=multi-user.target
UNIT
# Docker (the search containers bind-mount /mnt/index) must never start on the root disk's empty /mnt/index.
mkdir -p /etc/systemd/system/docker.service.d
printf '[Unit]\nRequires=nvme-mount.service\nAfter=nvme-mount.service\n' >/etc/systemd/system/docker.service.d/nvme.conf

# First boot only: every search deploy replaces this with infra/aws/search/vm/index-sync.sh (which leaves the cold
# countries' 40 m files in S3, docs/hot-cold-tiers.md).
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
Description=Earthgrep: copy the index from S3 to the NVMe
After=network-online.target nvme-mount.service
Wants=network-online.target
Requires=nvme-mount.service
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
systemctl enable --now nvme-mount.service
systemctl restart docker
systemctl enable index-sync.service
# Not started on the first boot: the copy above knows neither sources.env nor the hot/cold split, and on the 3.75 TB box
# it would fill the disk with a whole old build. The first search deploy (infra/aws/search/deploy.sh) installs the
# repo's vm/index-sync.sh in its place; start it after that (systemctl start index-sync). Later boots run that one.
echo "$(date -u +%FT%TZ) search boot done (deploy search, then: systemctl start index-sync)"
