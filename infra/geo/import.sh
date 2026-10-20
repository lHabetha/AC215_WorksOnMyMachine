#!/usr/bin/env bash
# One-off import of the Geofabrik US extract into PostGIS on the Geo VM (as root, on eg-geo; docs/ms2/geo.md).
#   sudo systemd-run --unit eg-osm-import --collect /opt/earthgrep/repo/infra/geo/import.sh   (survives logout)
#   sudo infra/geo/import.sh osm2pgsql indexes        only these phases (each finished phase is skipped on re-run;
#                                                      delete /mnt/geo/logs/phases/<phase>.done to redo one)
# Phases: download (+ md5), upload (extract + manifest.json -> gs://$BUCKET/osm/us-YYYYMMDD/), tune-import,
# osm2pgsql (flex, slim, flat nodes), indexes (GIN on tags), regions (Census 2024 states), analyze, tune-serving,
# sizes. Every phase logs its duration and the disk usage to /mnt/geo/logs/import-phases.jsonl.
# For a fresh re-import (weekly update): delete /mnt/geo/logs/phases/ and the old extract, then run it again;
# osm2pgsql --create replaces the tables.
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
cd "$REPO"
BUCKET=earthgrep-dev-layers
GEO=/mnt/geo
LOGS=$GEO/logs
MARK=$LOGS/phases
SOURCE_BASE=https://download.geofabrik.de/north-america
SOURCE_LATEST=$SOURCE_BASE/us-latest.osm.pbf
CENSUS_URL=https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_5m.zip
STYLE=infra/geo/earthgrep-osm.lua
THREADS=$(nproc)
mkdir -p "$GEO/osm" "$GEO/flat" "$MARK"
export PATH=$PATH:/snap/bin

log() { echo "$(date -u +%FT%TZ) [import] $*" | tee -a "$LOGS/import.log"; }
tools() { docker compose run --rm -T osm-tools "$@"; }
psql_admin() { docker compose exec -T postgis psql -X -v ON_ERROR_STOP=1 -U osm_admin -d osm "$@"; }
disk_json() { df -B1 --output=size,used,avail "$GEO" | awk 'NR == 2 {printf "{\"size\": %s, \"used\": %s, \"avail\": %s, \"used_pct\": %.1f}", $1, $2, $3, 100 * $2 / $1}'; }

phase() {  # phase NAME FUNCTION: run once, time it, log duration + disk usage
  local name=$1 fn=$2 t0 t1 rc
  if [ -f "$MARK/$name.done" ]; then log "skip $name (done $(cat "$MARK/$name.done"))"; return 0; fi
  log "phase $name: start"
  t0=$(date +%s)
  set +e; (set -e; "$fn"); rc=$?; set -e   # errexit (+ pipefail) inside the phase, its status out here
  t1=$(date +%s)
  printf '{"phase": "%s", "start": "%s", "seconds": %d, "rc": %d, "disk": %s}\n' "$name" \
    "$(date -u -d "@$t0" +%FT%TZ)" $((t1 - t0)) $rc "$(disk_json)" >>"$LOGS/import-phases.jsonl"
  if [ $rc != 0 ]; then log "phase $name: FAILED (rc $rc) after $((t1 - t0)) s"; exit $rc; fi
  date -u +%FT%TZ >"$MARK/$name.done"
  log "phase $name: done in $((t1 - t0)) s; disk $(disk_json)"
}

# The extract's dated name ("us-261018.osm.pbf"): us-latest redirects to it, so the md5, the bucket prefix and the
# manifest all refer to one fixed snapshot.
extract_name() {
  if [ -f "$GEO/osm/EXTRACT" ]; then cat "$GEO/osm/EXTRACT"; return; fi
  curl -fsSI "$SOURCE_LATEST" | tr -d '\r' | sed -n 's#^[Ll]ocation: .*/\(us-[0-9]\{6\}\.osm\.pbf\)$#\1#p' | tail -1
}

do_download() {
  local name want got
  name=$(extract_name)
  [ -n "$name" ] || { log "cannot resolve the dated extract behind $SOURCE_LATEST"; return 1; }
  echo "$name" >"$GEO/osm/EXTRACT"
  want=$(curl -fsSL "$SOURCE_BASE/$name.md5" | awk '{print $1}')
  [ -n "$want" ] || { log "no md5 for $name"; return 1; }
  # A copy fetched by hand as us-latest.osm.pbf is reused when its md5 matches the dated file.
  if [ ! -f "$GEO/osm/$name" ] && [ -f "$GEO/osm/us-latest.osm.pbf" ]; then mv "$GEO/osm/us-latest.osm.pbf" "$GEO/osm/$name"; fi
  if [ ! -f "$GEO/osm/$name" ]; then
    log "downloading $SOURCE_BASE/$name"
    curl -fsSL -R -o "$GEO/osm/$name.part" "$SOURCE_BASE/$name" && mv "$GEO/osm/$name.part" "$GEO/osm/$name"
  fi
  got=$(md5sum "$GEO/osm/$name" | awk '{print $1}')
  log "md5 $name: got $got, Geofabrik says $want"
  [ "$got" = "$want" ] || { log "md5 MISMATCH"; return 1; }
  echo "$got" >"$GEO/osm/$name.md5"
}

snapshot_date() { sed -E 's/^us-([0-9]{2})([0-9]{2})([0-9]{2}).*/20\1\2\3/' <<<"$(extract_name)"; }

do_upload() {
  local name day prefix info o2p
  name=$(extract_name); day=$(snapshot_date); prefix="gs://$BUCKET/osm/us-$day"
  info=$(tools osmium fileinfo -e -j "/mnt/geo/osm/$name")
  o2p=$(tools osm2pgsql --version 2>&1 | head -1)
  python3 - "$name" "$day" "$(cat "$GEO/osm/$name.md5")" "$(stat -c %s "$GEO/osm/$name")" "$o2p" \
    "$(sha256sum "$STYLE" | awk '{print $1}')" "$(git rev-parse HEAD)" "$SOURCE_BASE" "$info" \
    >"$GEO/osm/manifest.json" <<'PY'
import json, sys
name, day, md5, size, o2p, style_sha, commit, base, info = sys.argv[1:]
fi = json.loads(info)
print(json.dumps({
    "source_url": f"{base}/{name}",
    "source_latest_url": f"{base}/us-latest.osm.pbf",
    "extract": name,
    "snapshot_date": f"{day[:4]}-{day[4:6]}-{day[6:]}",
    "osm_replication_timestamp": fi.get("header", {}).get("option", {}).get("osmosis_replication_timestamp"),
    "osm_replication_url": fi.get("header", {}).get("option", {}).get("osmosis_replication_base_url"),
    "md5": md5,
    "size_bytes": int(size),
    "data": fi.get("data", {}),
    "osm2pgsql_version": o2p,
    "style_file": "infra/geo/earthgrep-osm.lua",
    "style_sha256": style_sha,
    "repo_commit": commit,
    "license": "ODbL 1.0, (c) OpenStreetMap contributors",
}, indent=2))
PY
  log "upload $name + manifest.json -> $prefix/"
  gcloud storage cp --no-user-output-enabled "$GEO/osm/$name" "$GEO/osm/manifest.json" "$prefix/"
  gcloud storage ls -l "$prefix/" | tee -a "$LOGS/import.log"
}

do_tune_import() { infra/geo/pg-tune.sh import | tee -a "$LOGS/import.log"; }
do_tune_serving() { infra/geo/pg-tune.sh serving | tee -a "$LOGS/import.log"; }

do_osm2pgsql() {
  local name
  name=$(extract_name)
  # --cache 0: node locations come from the flat-node file, which beats the RAM cache for a file this size.
  # Middle tables stay (no --drop), so osm2pgsql-replication can update the database later (docs/ms2/geo.md).
  tools osm2pgsql --database osm --user osm_admin --host postgis --create --slim --flat-nodes /mnt/geo/flat/nodes.bin --cache 0 \
    --number-processes "$THREADS" --output flex --style /geo/earthgrep-osm.lua \
    --log-level info --log-progress true "/mnt/geo/osm/$name" 2>&1 | tee -a "$LOGS/osm2pgsql.log"
  return "${PIPESTATUS[0]}"
}

do_indexes() {
  # GIN (jsonb_path_ops) answers tags @> '{"k": "v"}'; PostgreSQL 18 builds GIN indexes in parallel.
  psql_admin <<'SQL' 2>&1 | tee -a "$LOGS/import.log"
\timing on
SET maintenance_work_mem = '6GB';
SET max_parallel_maintenance_workers = 6;
CREATE INDEX IF NOT EXISTS osm_polygons_tags_gin ON osm_polygons USING gin (tags jsonb_path_ops);
CREATE INDEX IF NOT EXISTS osm_points_tags_gin ON osm_points USING gin (tags jsonb_path_ops);
CREATE INDEX IF NOT EXISTS osm_lines_tags_gin ON osm_lines USING gin (tags jsonb_path_ops);
SQL
  return "${PIPESTATUS[0]}"
}

do_regions() {
  # Census 2024 cartographic boundary states at 1:5,000,000: the same file the cluster index shards by and that
  # earthgrep_tools.states ships (simplified there). id = "US-XX".
  [ -s "$GEO/osm/cb_2024_us_state_5m.zip" ] || curl -fsSL -o "$GEO/osm/cb_2024_us_state_5m.zip" "$CENSUS_URL"
  tools ogr2ogr -f PostgreSQL "PG:dbname=osm host=postgis user=osm_admin" /vsizip//mnt/geo/osm/cb_2024_us_state_5m.zip -nln regions_census -overwrite \
    -t_srs EPSG:4326 -nlt PROMOTE_TO_MULTI -lco GEOMETRY_NAME=geom
  psql_admin <<'SQL' 2>&1 | tee -a "$LOGS/import.log"
BEGIN;
DROP TABLE IF EXISTS regions;
CREATE TABLE regions (
  id text PRIMARY KEY,                -- "US-MA"
  name text NOT NULL,
  searchable boolean NOT NULL,        -- has a shard in the cluster index (CONUS + DC)
  geom geometry(MultiPolygon, 4326) NOT NULL
);
INSERT INTO regions
SELECT 'US-' || stusps, name, stusps NOT IN ('AK', 'HI', 'PR', 'VI', 'GU', 'MP', 'AS'), ST_Multi(geom)
FROM regions_census;
CREATE INDEX regions_geom ON regions USING gist (geom);
DROP TABLE regions_census;
COMMIT;
SELECT count(*) AS regions, count(*) FILTER (WHERE searchable) AS searchable FROM regions;
SQL
  return "${PIPESTATUS[0]}"
}

do_analyze() {
  psql_admin -c 'VACUUM (ANALYZE, VERBOSE false)' 2>&1 | tee -a "$LOGS/import.log"
  return "${PIPESTATUS[0]}"
}

do_sizes() {
  psql_admin <<'SQL' 2>&1 | tee "$LOGS/sizes.txt" | tee -a "$LOGS/import.log"
SELECT relname AS table, n_live_tup AS rows_estimate,
       pg_size_pretty(pg_table_size(relid)) AS data, pg_size_pretty(pg_indexes_size(relid)) AS indexes,
       pg_size_pretty(pg_total_relation_size(relid)) AS total
FROM pg_stat_user_tables ORDER BY pg_total_relation_size(relid) DESC;
SELECT pg_size_pretty(pg_database_size('osm')) AS database;
SQL
  { du -sh "$GEO"/pg "$GEO"/flat "$GEO"/osm; df -h "$GEO"; } | tee -a "$LOGS/sizes.txt"
}

PHASES=("$@")
[ ${#PHASES[@]} -gt 0 ] || PHASES=(download upload tune-import osm2pgsql indexes regions analyze tune-serving sizes)
log "import.sh $(git log -1 --format='%h %s') phases: ${PHASES[*]}"
docker compose build -q osm-tools
for p in "${PHASES[@]}"; do
  case $p in
    sizes) do_sizes ;;   # always re-run
    *) phase "$p" "do_${p//-/_}" ;;
  esac
done
log "all phases done"
