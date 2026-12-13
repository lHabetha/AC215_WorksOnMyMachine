#!/usr/bin/env bash
# Rebuild the OSM database and swap it in. Runs ON the data box as root, with its instance role (never on the Mac):
#   infra/aws/ops/run.sh infra/aws/osm/osm-rebuild.sh [options]      start from the Mac (systemd unit eg-job-osm-rebuild)
#   infra/aws/ops/run.sh status osm-rebuild                           progress
# Options:
#   --ref REF          repo commit/branch whose infra/aws/osm + infra/geo files the build uses (default origin/main)
#   --test             small build: Uruguay only, r7i.2xlarge, 20 GB volume, 150 GB scratch, no PBF upload (every step)
#   --type TYPE        import VM instance type (default r7i.8xlarge: 32 vCPU, 256 GB)
#   --size GB          OSM volume size (default 650: the database was 352 GB on 28 Oct, 380 GB on 1 Nov; builds run on scratch)
#   --extracts "A B"   Geofabrik paths instead of extracts.txt (e.g. "south-america/uruguay")
#   --no-swap          build only; leave the new volume detached (tag State=built)
#   --swap-only VOL    no build: swap in a finished volume (State=built, e.g. after this script stopped before the swap)
#   --install-timer    also install eg-osm-rebuild.timer (monthly full rebuild at 03:00 UTC on the 1st)
#
# Steps: fetch the repo at REF -> upload the kit to s3://<data>/osm/<build>/kit/ -> create the OSM volume (gp3, fast
# while building) -> start eg-osm-build (terminates itself) -> attach the volume -> wait for DONE/FAILED in S3 ->
# slow the volume down to baseline gp3 -> swap: stop eg-osm-pg, unmount, detach the old volume, attach and mount the
# new one, start, check as osm_reader -> delete the old volume (or swap back if the check fails).
# While the swap runs (about a minute) osm_find falls back to Overpass by itself.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
EG=/opt/earthgrep
WORK=$EG/osm
REPO_URL=git@github.com:lHabetha/AC215_WorksOnMyMachine.git
ACCOUNT=094028239533
BUCKET=earthgrep-data-$ACCOUNT-usw2
OPS_BUCKET=earthgrep-ops-$ACCOUNT-usw2
# The index's 590 regions with names (python -m earthgrep_index.clusters.regionsets americas-europe; ids checked
# against the region files of index/l40-2025/), uploaded once by hand (README).
REGIONS=s3://$BUCKET/osm/regions.parquet
PG_IMAGE=postgis/postgis:18-3.6
DATA_IP=10.40.1.11
AZ=us-west-2b
log() { echo "$(date -u +%FT%TZ) [osm-rebuild] $*"; }

REF=origin/main TEST=0 TYPE=r7i.8xlarge SIZE=650 EXTRACTS="" SWAP=1 TIMER=0 UPLOAD_PBF=1 SCRATCH_GB=1000 SWAP_ONLY=""
while [ $# -gt 0 ]; do
  case $1 in
    --ref) REF=$2; shift ;;
    --test) TEST=1 TYPE=r7i.2xlarge SIZE=20 EXTRACTS=south-america/uruguay UPLOAD_PBF=0 SCRATCH_GB=150 ;;   # flat-node file: ~110 GB for any extract (max node id)
    --type) TYPE=$2; shift ;;
    --size) SIZE=$2; shift ;;
    --extracts) EXTRACTS=$2; shift ;;
    --no-swap) SWAP=0 ;;
    --swap-only) SWAP_ONLY=$2; shift ;;
    --install-timer) TIMER=1 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

exec 9>/run/eg-osm-rebuild.lock
flock -n 9 || { log "another rebuild is running"; exit 1; }

# --- the repo at REF (deploy key, as on the App VMs) -------------------------------------------------------------
dnf install -y -q git >/dev/null
if [ ! -f /root/.ssh/earthgrep_deploy ]; then
  install -d -m 700 /root/.ssh
  aws secretsmanager get-secret-value --secret-id earthgrep/shared/GITHUB_DEPLOY_KEY_B64 --query SecretString \
    --output text | base64 -d >/root/.ssh/earthgrep_deploy
  chmod 600 /root/.ssh/earthgrep_deploy
fi
grep -q earthgrep_deploy /root/.ssh/config 2>/dev/null ||
  printf 'Host github.com\n  IdentityFile /root/.ssh/earthgrep_deploy\n  IdentitiesOnly yes\n' >>/root/.ssh/config
grep -q '^github.com ssh-ed25519' /root/.ssh/known_hosts 2>/dev/null ||
  echo 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl' >>/root/.ssh/known_hosts
mkdir -p "$WORK"
[ -d "$WORK/repo/.git" ] || git clone -q "$REPO_URL" "$WORK/repo"
git -C "$WORK/repo" fetch -q --force origin '+refs/heads/*:refs/remotes/origin/*'
git -C "$WORK/repo" checkout -q --detach "$REF"
COMMIT=$(git -C "$WORK/repo" rev-parse HEAD)
R=$WORK/repo
log "repo at $REF = ${COMMIT:0:7} $(git -C "$R" log -1 --format=%s)"

# The timer runs the repo's copy of this script; it updates the repo (above) before each run.
if [ "$TIMER" = 1 ]; then
  cat >/etc/systemd/system/eg-osm-rebuild.service <<UNIT
[Unit]
Description=Earthgrep monthly OSM rebuild (infra/aws/osm/README.md)
After=docker.service
[Service]
Type=oneshot
Environment=AWS_REGION=$AWS_REGION
# Newest main first, then its copy of this script (which checks out the same commit again: no file changes).
ExecStart=/bin/bash -c 'git -C $R fetch -q origin && git -C $R checkout -q --detach origin/main && exec $R/infra/aws/osm/osm-rebuild.sh'
UNIT
  cat >/etc/systemd/system/eg-osm-rebuild.timer <<'UNIT'
[Unit]
Description=Monthly Earthgrep OSM rebuild
[Timer]
OnCalendar=*-*-01 03:00:00 UTC
Persistent=true
[Install]
WantedBy=timers.target
UNIT
  systemctl daemon-reload
  systemctl enable -q --now eg-osm-rebuild.timer
  log "timer: $(systemctl list-timers eg-osm-rebuild.timer --no-pager | sed -n 2p)"
fi

ec2() { aws ec2 "$@"; }
if [ -z "$SWAP_ONLY" ]; then
BUILD_ID=$(date -u +%Y%m%dT%H%MZ)$([ "$TEST" = 1 ] && echo -test || true)
PREFIX=s3://$BUCKET/osm/$BUILD_ID
log "build $BUILD_ID: $TYPE, ${SIZE} GB volume, extracts: ${EXTRACTS:-extracts.txt}"

# --- the kit the import VM downloads --------------------------------------------------------------------------------
KIT=$(mktemp -d)
cp "$R"/infra/aws/osm/{build.sh,extracts.txt,regions.sql,scopes.sql,padus.sql,padus.sh,energy.sql,energy.sh} "$R"/infra/geo/{Dockerfile,earthgrep-osm.lua,indexes.sql,roles.sql} "$KIT/"
echo "$COMMIT" >"$KIT/COMMIT"
aws s3 cp --only-show-errors "$REGIONS" "$KIT/regions.parquet" || { log "missing $REGIONS (see README)"; exit 1; }
aws s3 cp --only-show-errors --recursive "$KIT" "$PREFIX/kit/"
rm -rf "$KIT"

# --- volume + VM ------------------------------------------------------------------------------------------------------
tagspec() { echo "ResourceType=$1,Tags=[{Key=Name,Value=$2},{Key=Project,Value=earthgrep},{Key=Role,Value=$3},{Key=OsmBuild,Value=$BUILD_ID}]"; }
BUILD_IOPS=$((SIZE * 500 < 16000 ? SIZE * 500 : 16000))   # gp3: at most 500 IOPS per GiB
VOL=$(ec2 create-volume --availability-zone "$AZ" --size "$SIZE" --volume-type gp3 --iops "$BUILD_IOPS" --throughput 1000 \
  --encrypted --tag-specifications "$(tagspec volume "eg-osm-$BUILD_ID" osm)" --query VolumeId --output text)
ec2 create-tags --resources "$VOL" --tags Key=State,Value=building
ec2 wait volume-available --volume-ids "$VOL"
log "volume $VOL created"

cleanup_failed() {
  log "build failed: terminating the import VM, deleting $VOL"
  [ -z "${IID:-}" ] || ec2 terminate-instances --instance-ids "$IID" >/dev/null || true
  [ -z "${IID:-}" ] || ec2 wait instance-terminated --instance-ids "$IID" || true
  ec2 delete-volume --volume-id "$VOL" || log "could not delete $VOL: delete it by hand"
}

SUBNET=$(ec2 describe-subnets --filters Name=availability-zone,Values=$AZ Name=tag:Name,Values=earthgrep-public \
  --query 'Subnets[0].SubnetId' --output text)
SG=$(ec2 describe-security-groups --filters Name=group-name,Values=eg-osm-build --query 'SecurityGroups[0].GroupId' --output text)
AMI=$(aws ssm get-parameter --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
  --query Parameter.Value --output text)
USERDATA=$(mktemp)
cat >"$USERDATA" <<EOF
#!/usr/bin/env bash
mkdir -p /opt/osm/kit
until aws s3 cp --only-show-errors --recursive $PREFIX/kit/ /opt/osm/kit/; do sleep 10; done
BUILD_ID=$BUILD_ID BUCKET=$BUCKET OPS_BUCKET=$OPS_BUCKET REGION=$AWS_REGION OSM_VOLUME_ID=$VOL PG_IMAGE=$PG_IMAGE \
  EXTRACTS='$EXTRACTS' UPLOAD_PBF=$UPLOAD_PBF bash /opt/osm/kit/build.sh
EOF
IID=$(ec2 run-instances --image-id "$AMI" --instance-type "$TYPE" --subnet-id "$SUBNET" --security-group-ids "$SG" \
  --iam-instance-profile Name=eg-osm-build --instance-initiated-shutdown-behavior terminate \
  --metadata-options HttpTokens=required,HttpPutResponseHopLimit=2 \
  --block-device-mappings "[{\"DeviceName\":\"/dev/xvda\",\"Ebs\":{\"VolumeSize\":40,\"VolumeType\":\"gp3\",\"Encrypted\":true}},
    {\"DeviceName\":\"/dev/sdh\",\"Ebs\":{\"VolumeSize\":$SCRATCH_GB,\"VolumeType\":\"gp3\",\"Iops\":16000,\"Throughput\":1000,\"Encrypted\":true,\"DeleteOnTermination\":true}}]" \
  --user-data "file://$USERDATA" \
  --tag-specifications "$(tagspec instance eg-osm-build osm-build)" "$(tagspec volume eg-osm-build-disk osm-build)" \
  --query 'Instances[0].InstanceId' --output text) || { IID=""; rm -f "$USERDATA"; cleanup_failed; exit 1; }
rm -f "$USERDATA"
log "import VM $IID ($TYPE) starting"
ec2 wait instance-running --instance-ids "$IID"
ec2 attach-volume --volume-id "$VOL" --instance-id "$IID" --device /dev/sdf >/dev/null
log "volume attached; waiting for $PREFIX/DONE (full build: several hours)"

# --- wait --------------------------------------------------------------------------------------------------------------
deadline=$((SECONDS + 30 * 3600))
while :; do
  if aws s3 cp --quiet "$PREFIX/DONE" /tmp/osm-report.json 2>/dev/null; then break; fi
  if aws s3 cp --quiet "$PREFIX/FAILED" - 2>/dev/null; then cleanup_failed; exit 1; fi
  state=$(ec2 describe-instances --instance-ids "$IID" --query 'Reservations[0].Instances[0].State.Name' --output text)
  if [ "$state" = terminated ] || [ $SECONDS -gt $deadline ]; then
    sleep 60   # the marker may land just before the VM goes away
    aws s3 cp --quiet "$PREFIX/DONE" /tmp/osm-report.json 2>/dev/null && break
    log "import VM is $state without a result"; cleanup_failed; exit 1
  fi
  sleep 120
done
log "build done: $(python3 -c 'import json; r = json.load(open("/tmp/osm-report.json")); print(", ".join("%s %d min" % (p["phase"], p["seconds"] // 60) for p in r["phases"]))')"
ec2 wait instance-terminated --instance-ids "$IID"
ec2 wait volume-available --volume-ids "$VOL"
else
  VOL=$SWAP_ONLY
  BUILD_ID=$(ec2 describe-volumes --volume-ids "$VOL" --query "Volumes[0].Tags[?Key=='OsmBuild'].Value | [0]" --output text)
  PREFIX=s3://$BUCKET/osm/$BUILD_ID
  aws s3 ls "$PREFIX/DONE" >/dev/null || { log "$VOL: no $PREFIX/DONE, not a finished build"; exit 1; }
  log "swap only: $VOL (build $BUILD_ID)"
fi
# Serving speed (Linus, 4 Nov 2026: keep it). The data box has 32 GB RAM for a ~400 GB database, so the first query
# for a tag reads from disk: 5-10 s at 12,000 IOPS / 500 MB/s (28 Oct). ~$55/month over baseline gp3 (rough). Not
# fatal: EBS allows one change per volume every 6 h (e.g. after a resize).
SERVE_IOPS=12000 SERVE_MBPS=500
ec2 modify-volume --volume-id "$VOL" --iops "$SERVE_IOPS" --throughput "$SERVE_MBPS" >/dev/null ||
  log "could not set $VOL to $SERVE_IOPS IOPS / $SERVE_MBPS MB/s yet: run that by hand within a day"
ec2 create-tags --resources "$VOL" --tags Key=State,Value=built

if [ "$SWAP" = 0 ]; then log "--no-swap: $VOL left detached (State=built)"; exit 0; fi

# --- swap on this box ------------------------------------------------------------------------------------------------
READER_PW=$(aws secretsmanager get-secret-value --secret-id earthgrep/shared/OSM_READER_PASSWORD --query SecretString --output text)
SELF=$(TOKEN=$(curl -fsS -X PUT -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' http://169.254.169.254/latest/api/token) &&
  curl -fsS -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/instance-id)

cat >/etc/systemd/system/eg-osm-pg.service <<UNIT
[Unit]
Description=Earthgrep OSM Postgres on :5433 (volume at /osm, infra/aws/osm/README.md)
After=docker.service
Requires=docker.service
RequiresMountsFor=/osm
# Never initialise an empty database on a missing volume.
ConditionPathExists=/osm/pgdata/PG_VERSION
[Service]
ExecStartPre=-/usr/bin/docker rm -f osm-pg
ExecStart=/usr/bin/docker run --rm --name osm-pg --shm-size 2g -e PGDATA=/var/lib/postgresql/pgdata \
  -v /osm:/var/lib/postgresql -p $DATA_IP:5433:5432 -p 127.0.0.1:5433:5432 $PG_IMAGE postgres \
  -c shared_buffers=4GB -c effective_cache_size=12GB -c work_mem=64MB -c maintenance_work_mem=1GB \
  -c random_page_cost=1.1 -c effective_io_concurrency=200 -c max_connections=100 -c max_worker_processes=4 \
  -c max_parallel_workers=4 -c max_parallel_workers_per_gather=2 -c jit=off -c password_encryption=scram-sha-256
ExecStop=/usr/bin/docker stop -t 120 osm-pg
Restart=on-failure
RestartSec=10
[Install]
WantedBy=multi-user.target
UNIT
grep -q 'LABEL=egosm' /etc/fstab || echo 'LABEL=egosm /osm xfs defaults,noatime,nofail 0 2' >>/etc/fstab
mkdir -p /osm
systemctl daemon-reload
systemctl enable -q eg-osm-pg.service

attached_osm() {   # the Role=osm volume attached to this box, if any
  ec2 describe-volumes --filters Name=attachment.instance-id,Values="$SELF" Name=tag:Role,Values=osm \
    --query 'Volumes[0].VolumeId' --output text | sed 's/^None$//'
}
unmount_osm() {
  systemctl stop eg-osm-pg.service || true
  ! mountpoint -q /osm || umount /osm
}
mount_osm() {   # mount_osm VOLUME
  ec2 attach-volume --volume-id "$1" --instance-id "$SELF" --device /dev/sdg >/dev/null
  ec2 wait volume-in-use --volume-ids "$1"
  local dev=/dev/disk/by-id/nvme-Amazon_Elastic_Block_Store_${1/-/}
  for _ in $(seq 60); do [ -e "$dev" ] && break; sleep 2; done
  mount -o noatime "$dev" /osm
  systemctl start eg-osm-pg.service
}
detach() { ec2 detach-volume --volume-id "$1" >/dev/null; ec2 wait volume-available --volume-ids "$1"; }
check() {   # as the App VMs will connect: osm_reader over TCP
  local n
  for _ in $(seq 60); do docker exec osm-pg pg_isready -q -h 127.0.0.1 -U osm_reader -d osm 2>/dev/null && break; sleep 2; done
  n=$(docker exec -e PGPASSWORD="$READER_PW" osm-pg psql -X -qAt -h 127.0.0.1 -U osm_reader -d osm \
    -c "SELECT (SELECT count(*) FROM regions) || ' regions, '
            || (SELECT count(*) FROM (SELECT 1 FROM osm_polygons LIMIT 1000) s) || ' polygons (of the first 1000)'") || return 1
  log "check: $n"
  # At least the live index's 590 regions; 631 once osm/regions.parquet also has the 2025 recluster's (recluster step 12).
  [[ $n =~ ^([0-9]+)\ regions,\ 1000\ polygons ]] && (( BASH_REMATCH[1] >= 590 ))
}

OLD=$(attached_osm)
log "swap: ${OLD:-no volume} -> $VOL"
unmount_osm
[ -z "$OLD" ] || detach "$OLD"
mount_osm "$VOL"
if check; then
  ec2 create-tags --resources "$VOL" --tags Key=State,Value=serving
  if [ -n "$OLD" ]; then ec2 delete-volume --volume-id "$OLD" && log "old volume $OLD deleted"; fi
  log "serving $BUILD_ID from $VOL on $DATA_IP:5433"
  echo "$(date -u +%FT%TZ) LIVE: serving from $VOL on $DATA_IP:5433, check passed" | aws s3 cp --quiet - "$PREFIX/STATUS" || true
else
  log "check FAILED on $VOL: swapping back"
  echo "$(date -u +%FT%TZ) CHECK FAILED on $VOL: old volume back in service" | aws s3 cp --quiet - "$PREFIX/STATUS" || true
  unmount_osm; detach "$VOL"
  ec2 create-tags --resources "$VOL" --tags Key=State,Value=failed-check
  [ -z "$OLD" ] || { mount_osm "$OLD"; check || true; }
  exit 1
fi

# Keep the merged extracts of the newest two full builds in S3.
aws s3 ls "s3://$BUCKET/osm/" | awk '{print $2}' | grep -v -- -test/ | sort | head -n -2 | while read -r old; do
  aws s3 rm --quiet "s3://$BUCKET/osm/${old}merged.osm.pbf" 2>/dev/null || true
done
log "done"
