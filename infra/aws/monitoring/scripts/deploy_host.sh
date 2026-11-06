#!/usr/bin/env bash
# Initial monitoring deployment only. Run after explicit host/DB/IAM approval.
# Existing application containers, secrets, network rules and databases are not changed here.
# Normally started from the Mac by scripts/deploy-ops.sh. Optional environment for ops.earthgrep.com:
#   MONITOR_OPS_HOSTNAME    e.g. ops.earthgrep.com: Grafana listens on the VPC address for the tunnel route
#   MONITOR_ACCESS_TEAM     <team>.cloudflareaccess.com (Zero Trust team domain)
#   MONITOR_ACCESS_AUD      the Access application's 64-hex AUD tag
#   MONITOR_ADMIN_EMAILS    comma-separated emails that become Grafana Admin (everyone else on the list: Viewer)
set -euo pipefail
umask 077
bundle_name=${1:?Pass the reviewed bundle filename}
version_id=${2:?Pass the immutable S3 object version}
expected_sha256=${3:?Pass the reviewed SHA256}
DATA_IP=10.40.1.11  # infra/aws/common.py DATA_IP
ops_host=${MONITOR_OPS_HOSTNAME:-}
grafana_addr=127.0.0.1
if [ -n "$ops_host" ]; then
  [[ "$ops_host" =~ ^[a-z0-9-]+\.earthgrep\.com$ ]]
  [[ "${MONITOR_ACCESS_TEAM:?}" =~ ^[a-z0-9-]+\.cloudflareaccess\.com$ ]]
  [[ "${MONITOR_ACCESS_AUD:?}" =~ ^[0-9a-f]{64}$ ]]
  [[ "${MONITOR_ADMIN_EMAILS:?}" =~ ^[^[:space:]\'\",@]+@[^[:space:]\'\",@]+(,[^[:space:]\'\",@]+@[^[:space:]\'\",@]+)*$ ]]
  grafana_addr=$DATA_IP
fi
[[ "$bundle_name" =~ ^earthgrep-monitoring-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\.tar\.gz$ ]]
[[ "$expected_sha256" =~ ^[0-9a-f]{64}$ ]]
[ "$(id -u)" = 0 ]
[ "$(uname -m)" = x86_64 ]
[ "$(awk '/MemAvailable:/{print $2}' /proc/meminfo)" -gt 2097152 ]
[ "$(df -Pk / | awk 'NR==2 {print $4}')" -gt 3145728 ]
for f in monitor_db_password collector_dsn; do
  test -f "/opt/earthgrep/monitoring-secrets/$f" ||
    { echo "missing /opt/earthgrep/monitoring-secrets/$f: run sql/install_host.py on this box first" >&2; exit 1; }
done
test -z "$(docker ps -aq --filter label=com.docker.compose.project=earthgrep-monitoring)" ||
  { echo "monitoring already runs here; redeploy with deploy-ops.sh ... --replace" >&2; exit 1; }
python3 - "$grafana_addr" <<'PY'
import socket, sys
with socket.socket() as sock:
    # Fails only if something listens there; TIME_WAIT leftovers of a just-removed Grafana are fine (--replace).
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((sys.argv[1], 3300))
PY
release_parent=/opt/earthgrep/monitoring-releases
release="$release_parent/${bundle_name%.tar.gz}"
mkdir -p "$release_parent"
mkdir "$release"
archive="$release_parent/$bundle_name"
# The eg-data role may read logs/data/* (s3:GetObject) but not specific versions (s3:GetObjectVersion). The
# bundle name is unique (timestamp + commit) and the SHA256 check below pins the exact bytes; the version id is
# only recorded.
echo "bundle $bundle_name, S3 version $version_id"
aws s3api get-object --region us-west-2 --bucket earthgrep-ops-094028239533-usw2 \
  --key "logs/data/monitoring-deploy/$bundle_name" "$archive" >/dev/null
printf '%s  %s\n' "$expected_sha256" "$archive" | sha256sum -c -
tar -xzf "$archive" -C "$release" --no-same-owner --no-same-permissions
python3 - "$release" <<'PY'
import hashlib,json,pathlib,sys
root=pathlib.Path(sys.argv[1])
manifest=json.loads((root/'monitoring-release.json').read_text())
assert manifest['available_environments']==['dev']
for name,digest in manifest['files'].items():
    path=(root/name).resolve()
    assert root.resolve() in path.parents and path.is_file() and not path.is_symlink()
    assert hashlib.sha256(path.read_bytes()).hexdigest()==digest,name
    path.chmod(0o644)
    for parent in path.parents:
        if parent==root.resolve():
            break
        parent.chmod(0o755)
print('All release file checksums verified; dev-only deployment.')
PY
export DOCKER_CONFIG="$release/docker-config"
mkdir -p "$DOCKER_CONFIG/cli-plugins"
curl --fail --silent --show-error --location --max-time 180 \
  https://github.com/docker/compose/releases/download/v5.7.0/docker-compose-linux-x86_64 \
  --output "$DOCKER_CONFIG/cli-plugins/docker-compose"
printf '%s  %s\n' 7758048ad38e580f22559603312874fec8bb638d021a9e64182385fc17cc12a2 \
  "$DOCKER_CONFIG/cli-plugins/docker-compose" | sha256sum -c -
chmod 700 "$DOCKER_CONFIG/cli-plugins/docker-compose"
docker compose version
cat >"$release/runtime.env" <<'ENV'
MONITOR_SECRETS_DIR=/opt/earthgrep/monitoring-secrets
MONITOR_GRAFANA_ADMIN_USER=nic
MONITOR_AWS_ROLE_ARN=arn:aws:iam::094028239533:role/eg-monitoring-read
MONITOR_GUARDDUTY_DETECTOR_ID=06cb928913254345af4822bb79431477
ENV
if [ -n "$ops_host" ]; then
  # Double quotes: this file is both sourced by bash and read by docker compose --env-file.
  admins=$(printf '%s' "$MONITOR_ADMIN_EMAILS" | sed "s/[^,]*/'&'/g")
  cat >>"$release/runtime.env" <<ENV
MONITOR_GRAFANA_HTTP_ADDR=$grafana_addr
MONITOR_GRAFANA_ROOT_URL=https://$ops_host
MONITOR_ACCESS_ENABLED=true
MONITOR_ACCESS_JWKS_URL=https://$MONITOR_ACCESS_TEAM/cdn-cgi/access/certs
MONITOR_ACCESS_EXPECT_CLAIMS='{"iss":"https://$MONITOR_ACCESS_TEAM","aud":["$MONITOR_ACCESS_AUD"]}'
MONITOR_ACCESS_ROLE_PATH="contains([$admins], email) && 'Admin' || 'Viewer'"
MONITOR_ACCESS_LOGOUT_URL=https://$MONITOR_ACCESS_TEAM/cdn-cgi/access/logout
ENV
else
  printf 'MONITOR_GRAFANA_ROOT_URL=http://localhost:3301\n' >>"$release/runtime.env"
fi
printf 'MONITOR_COLLECTOR_IMAGE=earthgrep-monitoring-collector:%s\n' "${expected_sha256:0:16}" >>"$release/runtime.env"
set -a
. "$release/runtime.env"
set +a
cd "$release/infra/aws/monitoring"
python3 scripts/production_setup.py
docker compose --env-file "$release/runtime.env" -f compose.production.yml config --quiet
# The AWS cache schema is re-runnable (IF NOT EXISTS, constraint upgrade), so each release brings its new tables.
for f in monitor_db_password collector_password; do test -f "$MONITOR_SECRETS_DIR/$f"; done
MONITOR_DB_PASSWORD=$(cat "$MONITOR_SECRETS_DIR/monitor_db_password") \
MONITOR_COLLECTOR_PASSWORD=$(cat "$MONITOR_SECRETS_DIR/collector_password") \
  docker exec -i -e MONITOR_DB_PASSWORD -e MONITOR_COLLECTOR_PASSWORD pg \
  psql -X -q -U postgres -d earthgrep_monitoring -v ON_ERROR_STOP=1 <sql/03_aws_store.sql >/dev/null
echo "earthgrep_monitoring schema up to date"
cd "$release"
DOCKER_BUILDKIT=0 docker build --memory 1g --cpu-period 100000 --cpu-quota 50000 \
  -f infra/aws/monitoring/collector/Dockerfile -t "$MONITOR_COLLECTOR_IMAGE" .
cd "$release/infra/aws/monitoring"
docker compose --env-file "$release/runtime.env" -f compose.production.yml pull grafana
docker compose --env-file "$release/runtime.env" -f compose.production.yml up -d --no-build --wait --wait-timeout 240
python3 scripts/live_verify.py --url "http://$grafana_addr:3300" --password-file "$MONITOR_SECRETS_DIR/grafana_password" \
  --available-environments dev --instance-id i-020e2d328aaa680f5 --report "$release/live-check.json"
docker compose --env-file "$release/runtime.env" -f compose.production.yml ps
printf 'Monitoring release: %s\n' "$release"
