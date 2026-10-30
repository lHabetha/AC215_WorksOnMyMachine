#!/usr/bin/env bash
# Build regions_parts (scopes.sql) and load PAD-US (padus.sh) into the LIVE OSM database on the data box, without
# a rebuild. Runs ON the data box as root, with its instance role:
#   infra/aws/ops/run.sh infra/aws/osm/scopes-apply.sh [--ref REF] [--no-padus | --padus-only] [--key-indexes]
#   infra/aws/ops/run.sh status scopes-apply
# Every monthly rebuild (build.sh phases indexes, scopes, padus) makes the same tables and indexes, so this is only
# needed once, between a merge and the next rebuild. Idempotent: tables are built in schema scopes_build and swapped
# in at the end; osm_find and other readers keep working throughout.
# --key-indexes also builds the P23 key indexes (boundary, military, place) on osm_polygons: three full scans of the
# largest table (tens of minutes of disk reads, readers slower meanwhile). Off by default: the resolver's k=v lookups
# already use the tags GIN; the next rebuild creates them anyway.
# Shares the rebuild's lock: it never runs during a rebuild (and a rebuild started meanwhile exits at once).
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
EG=/opt/earthgrep
R=$EG/osm/repo   # the rebuild's checkout (osm-rebuild.sh); same deploy key
REPO_URL=git@github.com:lHabetha/AC215_WorksOnMyMachine.git
BUCKET=earthgrep-data-094028239533-usw2
WORK=/osm/work   # on the OSM volume (500+ GB free); the PAD-US zip is 1.5 GB
log() { echo "$(date -u +%FT%TZ) [scopes-apply] $*"; }

REF=origin/main SCOPES=1 PADUS=1 KEYIDX=0
while [ $# -gt 0 ]; do
  case $1 in
    --ref) REF=$2; shift ;;
    --no-padus) PADUS=0 ;;
    --padus-only) SCOPES=0 ;;
    --key-indexes) KEYIDX=1 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

exec 9>/run/eg-osm-rebuild.lock
flock -n 9 || { log "an OSM rebuild is running: try again after it"; exit 1; }

# --- checks before touching anything --------------------------------------------------------------------------------
docker exec osm-pg pg_isready -q -U osm_admin -d osm || { log "osm-pg is not ready"; exit 1; }
free_gb=$(df --output=avail -BG /osm | tail -1 | tr -dc 0-9)
[ "$free_gb" -ge 100 ] || { log "only ${free_gb} GB free on /osm (need 100)"; exit 1; }
log "/osm: ${free_gb} GB free; database $(docker exec osm-pg psql -X -qAt -U osm_admin -d osm -c "SELECT pg_size_pretty(pg_database_size('osm'))")"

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
if [ "$SCOPES" = 1 ]; then
  log "scopes.sql: regions_parts"
  $PSQL -v ON_ERROR_STOP=1 <"$R/infra/aws/osm/scopes.sql"
  log "scopes.sql done in $(((SECONDS - t0) / 60)) min"
fi
if [ "$KEYIDX" = 1 ]; then
  for k in boundary military place; do
    t2=$SECONDS
    echo "SET maintenance_work_mem = '2GB'; SET statement_timeout = 0;
      CREATE INDEX IF NOT EXISTS osm_polygons_${k}_x ON osm_polygons ((tags ->> '$k')) WHERE tags ? '$k';" |
      $PSQL -v ON_ERROR_STOP=1
    log "osm_polygons_${k}_x in $(((SECONDS - t2) / 60)) min"
  done
fi
if [ "$PADUS" = 1 ]; then
  t1=$SECONDS
  docker build -q -t osm-tools "$R/infra/geo" >/dev/null   # gdal-bin (ogr2ogr) + psql, as on the import VM
  mkdir -p "$WORK"
  PSQL=$PSQL GDAL="docker run --rm -i -v $WORK:$WORK osm-tools" BUCKET=$BUCKET MWM=2GB \
    bash "$R/infra/aws/osm/padus.sh" "$WORK"
  rm -rf "$WORK/padus"
  log "PAD-US done in $(((SECONDS - t1) / 60)) min"
fi
docker exec osm-pg psql -X -qAt -U osm_admin -d osm -c \
  "SELECT relname || ' ' || pg_size_pretty(pg_total_relation_size(relid)) FROM pg_stat_user_tables
   WHERE relname IN ('regions_parts', 'padus') ORDER BY relname"
log "done in $(((SECONDS - t0) / 60)) min; /osm $(df --output=avail -BG /osm | tail -1 | tr -d ' ') free"
