#!/usr/bin/env bash
# Data box first boot (cloud-init user data, rendered by infra/aws/data.py). Safe to re-run over SSM:
#   sudo /opt/earthgrep/boot/data.sh
# Postgres 16 + PostGIS and Redis in Docker, data on the 1 TB EBS volume at /data, hourly dumps to S3.
set -euo pipefail
exec > >(tee -a /var/log/earthgrep-boot.log) 2>&1
echo "$(date -u +%FT%TZ) data boot start"

VOLUME_ID='${volume_id}'
OPS_BUCKET='${ops_bucket}'
DATA_IP='${data_ip}'
REGION='${region}'
PG_IMAGE='postgis/postgis:16-3.5'
REDIS_IMAGE='redis:7.4'

mkdir -p /opt/earthgrep/boot
cp -f "$0" /opt/earthgrep/boot/data.sh 2>/dev/null || true

dnf install -y -q docker xfsprogs
systemctl enable --now docker

# The volume is attached after the instance starts: wait for it, format it once, mount it by UUID.
dev=/dev/disk/by-id/nvme-Amazon_Elastic_Block_Store_${VOLUME_ID/-/}
for _ in $(seq 120); do [ -e "$dev" ] && break; sleep 5; done
[ -e "$dev" ] || { echo "data volume $VOLUME_ID never appeared" >&2; exit 1; }
blkid "$dev" >/dev/null || mkfs.xfs -q -L egdata "$dev"
uuid=$(blkid -s UUID -o value "$dev")
mkdir -p /data
grep -q "$uuid" /etc/fstab || echo "UUID=$uuid /data xfs defaults,noatime,nofail 0 2" >>/etc/fstab
mountpoint -q /data || mount /data
mkdir -p /data/pg /data/redis
# nofail keeps the box bootable without the volume, so Docker must wait for it: otherwise Postgres and Redis would
# start on an empty /data on the root disk.
mkdir -p /etc/systemd/system/docker.service.d
printf '[Unit]\nRequiresMountsFor=/data\n' >/etc/systemd/system/docker.service.d/data-mount.conf
systemctl daemon-reload

secret() { aws secretsmanager get-secret-value --region "$REGION" --secret-id "$1" --query SecretString --output text; }
PG_PASSWORD=$(secret earthgrep/shared/POSTGRES_ADMIN_PASSWORD)
REDIS_PASSWORD=$(secret earthgrep/shared/REDIS_PASSWORD)
umask 077
printf 'POSTGRES_PASSWORD=%s\n' "$PG_PASSWORD" >/opt/earthgrep/pg.env
printf 'requirepass %s\n' "$REDIS_PASSWORD" >/opt/earthgrep/redis-auth.conf
chown 999:999 /opt/earthgrep/redis-auth.conf   # redis in the official image runs as uid 999
umask 022

# Postgres: 32 GB box, shared with Redis (capped at 6 GB). Published on the VPC address and localhost only.
FRESH=0
[ -d /data/pg/pgdata ] || FRESH=1
if ! docker inspect pg >/dev/null 2>&1; then
  docker run -d --name pg --restart unless-stopped --shm-size 4g \
    --env-file /opt/earthgrep/pg.env -e PGDATA=/var/lib/postgresql/data/pgdata \
    -v /data/pg:/var/lib/postgresql/data \
    -p "$DATA_IP:5432:5432" -p 127.0.0.1:5432:5432 \
    "$PG_IMAGE" postgres \
    -c shared_buffers=8GB -c effective_cache_size=20GB -c work_mem=64MB -c maintenance_work_mem=2GB \
    -c max_connections=300 -c wal_compression=on -c max_wal_size=8GB -c random_page_cost=1.1 \
    -c effective_io_concurrency=200 -c password_encryption=scram-sha-256
fi
# On a fresh volume the image's entrypoint first runs a temporary server (initdb + PostGIS setup) and then restarts,
# so pg_isready can answer from the temporary one: wait for the entrypoint's "init process complete" first.
if [ "$FRESH" = 1 ]; then
  for _ in $(seq 150); do docker logs pg 2>&1 | grep -q 'init process complete' && break; sleep 2; done
fi
for _ in $(seq 60); do docker exec pg pg_isready -U postgres -q && break; sleep 2; done
psql() { docker exec -i pg psql -U postgres -v ON_ERROR_STOP=1 -qAt "$@"; }
for db in earthgrep_app earthgrep_dev osm; do
  [ "$(psql -c "SELECT 1 FROM pg_database WHERE datname = '$db'")" = 1 ] || psql -c "CREATE DATABASE $db"
  psql -d "$db" -c 'CREATE EXTENSION IF NOT EXISTS postgis'
done
psql -d osm -c 'CREATE EXTENSION IF NOT EXISTS hstore'

# Redis: job queue and cache (db 0 = app, db 1 = dev). Never evicts (jobs must not vanish); AOF on the EBS volume.
if ! docker inspect redis >/dev/null 2>&1; then
  docker run -d --name redis --restart unless-stopped \
    -v /data/redis:/data -v /opt/earthgrep/redis-auth.conf:/usr/local/etc/redis/auth.conf:ro \
    -p "$DATA_IP:6379:6379" -p 127.0.0.1:6379:6379 \
    "$REDIS_IMAGE" redis-server --include /usr/local/etc/redis/auth.conf \
    --appendonly yes --maxmemory 6gb --maxmemory-policy noeviction --databases 16
fi

# Hourly dumps of the app and dev databases (custom format) + roles to S3; the 07:00 UTC one is also kept as daily.
# osm is not dumped (rebuildable import, covered by the daily volume snapshots).
cat >/opt/earthgrep/pg-backup.sh <<BACKUP
#!/usr/bin/env bash
set -euo pipefail
ts=\$(date -u +%Y%m%dT%H%M%SZ)
tmp=\$(mktemp -d)
trap 'rm -rf "\$tmp"' EXIT
docker exec pg pg_dumpall -U postgres --globals-only >"\$tmp/globals.sql"
for db in earthgrep_app earthgrep_dev; do docker exec pg pg_dump -U postgres -Fc "\$db" >"\$tmp/\$db.dump"; done
aws s3 cp --quiet --recursive "\$tmp" "s3://$OPS_BUCKET/backups/postgres/hourly/\$ts/"
if [ "\$(date -u +%H)" = 07 ]; then
  aws s3 cp --quiet --recursive "\$tmp" "s3://$OPS_BUCKET/backups/postgres/daily/\$ts/"
fi
echo "\$(date -u +%FT%TZ) backup ok: \$ts (\$(du -sh "\$tmp" | cut -f1))"
BACKUP
chmod 700 /opt/earthgrep/pg-backup.sh
cat >/etc/systemd/system/pg-backup.service <<'UNIT'
[Unit]
Description=Earthgrep Postgres dump to S3
After=docker.service
[Service]
Type=oneshot
ExecStart=/opt/earthgrep/pg-backup.sh
UNIT
cat >/etc/systemd/system/pg-backup.timer <<'UNIT'
[Unit]
Description=Hourly Earthgrep Postgres dump
[Timer]
OnCalendar=hourly
RandomizedDelaySec=120
Persistent=true
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now pg-backup.timer
systemctl start pg-backup.service

echo "$(date -u +%FT%TZ) data boot done"
