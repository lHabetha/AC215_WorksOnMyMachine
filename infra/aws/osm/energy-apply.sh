#!/usr/bin/env bash
# Load the US energy tables (energy.sh + energy.sql: energy_assets, energy_osm_extra, energy_query, energy_turbines,
# energy_state_totals and the energy_* functions) into the LIVE OSM database on the data box, without a rebuild.
# Runs ON the data box as root, with its instance role:
#   infra/aws/ops/run.sh infra/aws/osm/energy-apply.sh [--ref REF] [--version 2026-12]
#   infra/aws/ops/run.sh status energy-apply
# ENERGY_GPKG=<local file>: load that file instead of the one in S3 (energy-load.sh, the ops step, passes its build).
# Needs energy_us.gpkg at s3://<data>/osm/energy/<version>/ (docs/ms5/energy-capacity.md: energy_fetch.sh +
# energy_build.py make it from public EIA/USGS files). Every monthly rebuild (build.sh phase energy) makes the same
# tables, so this is only needed once, between a merge and the next rebuild. Idempotent: built in schema energy_build
# and swapped in at the end (about a minute on a laptop for the whole US); osm_find and other readers keep working.
# Shares the rebuild's lock: it never runs during a rebuild (and a rebuild started meanwhile exits at once).
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
EG=/opt/earthgrep
R=$EG/osm/repo   # the rebuild's checkout (osm-rebuild.sh); same deploy key
REPO_URL=git@github.com:lHabetha/AC215_WorksOnMyMachine.git
BUCKET=earthgrep-data-094028239533-usw2
WORK=/osm/work
log() { echo "$(date -u +%FT%TZ) [energy-apply] $*"; }

REF=origin/main VERSION=2026-12
while [ $# -gt 0 ]; do
  case $1 in
    --ref) REF=$2; shift ;;
    --version) VERSION=$2; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

exec 9>/run/eg-osm-rebuild.lock
flock -n 9 || { log "an OSM rebuild is running: try again after it"; exit 1; }

# --- checks before touching anything --------------------------------------------------------------------------------
docker exec osm-pg pg_isready -q -U osm_admin -d osm || { log "osm-pg is not ready"; exit 1; }
if [ -n "${ENERGY_GPKG:-}" ]; then
  [ -s "$ENERGY_GPKG" ] || { log "ENERGY_GPKG=$ENERGY_GPKG is missing or empty"; exit 1; }
else
  aws s3 ls "s3://$BUCKET/osm/energy/$VERSION/energy_us.gpkg" >/dev/null ||
    { log "no s3://$BUCKET/osm/energy/$VERSION/energy_us.gpkg: copy it there first (docs/ms5/energy-capacity.md)"; exit 1; }
fi
free_gb=$(df --output=avail -BG /osm | tail -1 | tr -dc 0-9)
[ "$free_gb" -ge 5 ] || { log "only ${free_gb} GB free on /osm (need 5)"; exit 1; }

# --- the repo at REF ------------------------------------------------------------------------------------------------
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
command -v git >/dev/null || dnf install -y -q git >/dev/null
[ -d "$R/.git" ] || git clone -q "$REPO_URL" "$R"
git -C "$R" fetch -q --force origin '+refs/heads/*:refs/remotes/origin/*'
git -C "$R" checkout -q --detach "$REF"
log "repo at $REF = $(git -C "$R" log -1 --format='%h %s')"

# Superuser psql over the container's local socket (the admin password is never stored). -i: SQL from stdin.
PSQL="docker exec -i osm-pg psql -X -q -U osm_admin -d osm"
t0=$SECONDS
docker build -q -t osm-tools "$R/infra/geo" >/dev/null   # gdal-bin (ogr2ogr) + psql, as on the import VM
mkdir -p "$WORK"
PSQL=$PSQL GDAL="docker run --rm -i -v $WORK:$WORK osm-tools" BUCKET=$BUCKET MWM=2GB ENERGY_VERSION=$VERSION \
  ENERGY_GPKG=${ENERGY_GPKG:-} bash "$R/infra/aws/osm/energy.sh" "$WORK"
rm -rf "$WORK/energy"
# The lookup the agent's show runs, as osm_reader would: one asset near the Gemini solar plant (NV).
docker exec osm-pg psql -X -qAt -U osm_admin -d osm -c \
  "SELECT 'check: ' || name || ' ' || capacity_mw || ' MW' FROM energy_near(ST_SetSRID(ST_MakePoint(-114.758, 36.477), 4326), 1000)
   WHERE category = 'solar_pv' LIMIT 1"
docker exec osm-pg psql -X -qAt -U osm_admin -d osm -c \
  "SELECT relname || ' ' || n_live_tup || ' rows ' || pg_size_pretty(pg_total_relation_size(relid)) FROM pg_stat_user_tables
   WHERE relname LIKE 'energy_%' ORDER BY relname"
log "done in $(((SECONDS - t0) / 60)) min"
