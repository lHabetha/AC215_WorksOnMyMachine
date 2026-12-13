#!/usr/bin/env bash
# Runs ON the temporary import VM eg-osm-build, as root (its user data downloads the kit from S3 and starts this).
# infra/aws/osm/osm-rebuild.sh on the data box starts the VM, attaches the empty OSM volume and waits for the marker
# this script writes at the end: s3://<bucket>/osm/<build>/DONE (report.json) or FAILED (last log lines).
# Then the VM powers off, and terminates (instance-initiated shutdown behaviour = terminate).
#
# Phases: download the Geofabrik extracts (+ md5) -> osmium merge -> osm2pgsql flex (--slim --drop: no middle
# tables, no flat-node file kept, so no diff updates; we rebuild instead) -> GIN + key indexes -> regions (the 590
# region outlines of the index, regions.parquet) -> osm_reader role -> scope tables (scopes.sql) -> PAD-US (padus.sh)
# -> US energy assets (energy.sh, after the OSM tables: it joins their outlines) -> VACUUM ANALYZE -> timed checks
# -> clean stop.
# Env (from the user data): BUILD_ID BUCKET OPS_BUCKET REGION OSM_VOLUME_ID PG_IMAGE [EXTRACTS] [UPLOAD_PBF=1]
set -euo pipefail
: "${BUILD_ID:?}" "${BUCKET:?}" "${OPS_BUCKET:?}" "${REGION:?}" "${OSM_VOLUME_ID:?}" "${PG_IMAGE:?}"
KIT=/opt/osm/kit
SCRATCH=/scratch
LOG=/var/log/eg-osm-build.log
PREFIX="s3://$BUCKET/osm/$BUILD_ID"
GEOFABRIK=https://download.geofabrik.de
exec > >(tee -a "$LOG") 2>&1
log() { echo "$(date -u +%FT%TZ) [osm-build] $*"; }

finish() {
  local rc=$?
  status "build $( [ $rc = 0 ] && echo DONE || echo "FAILED (rc $rc)" ); swap and check follow on the data box"
  if [ $rc = 0 ]; then
    aws s3 cp --quiet "$SCRATCH/report.json" "$PREFIX/DONE"
  else
    log "FAILED (rc $rc)"
    tail -n 80 "$LOG" | aws s3 cp --quiet - "$PREFIX/FAILED" || true
  fi
  aws s3 cp --quiet "$LOG" "s3://$OPS_BUCKET/logs/osm/$BUILD_ID-build.log" || true
  [ "${KEEP_ON_FAILURE:-0}" = 1 ] && [ $rc != 0 ] && { log "KEEP_ON_FAILURE=1: staying up for debugging"; exit $rc; }
  shutdown -h +1 "osm build finished"
}
trap finish EXIT

status() {   # progress in S3, readable without the VM: osm/<build>/STATUS (one line) and the log so far
  echo "$(date -u +%FT%TZ) $*" | aws s3 cp --quiet - "$PREFIX/STATUS" || true
  aws s3 cp --quiet "$LOG" "s3://$OPS_BUCKET/logs/osm/$BUILD_ID-build.log" || true
}

phase() {   # phase NAME FUNCTION: run, time, record
  local t0=$SECONDS
  log "phase $1: start"
  status "running $1 (done: $(paste -sd' ' "$SCRATCH/phases.jsonl" | grep -o '"phase": "[a-z0-9-]*"' | cut -d'"' -f4 | paste -sd,))"
  "$2"
  log "phase $1: done in $((SECONDS - t0)) s; scratch $(df -h --output=used "$SCRATCH" | tail -1), osm $(df -h --output=used /osm | tail -1)"
  echo "{\"phase\": \"$1\", \"seconds\": $((SECONDS - t0))}" >>"$SCRATCH/phases.jsonl"
}

# --- machine -------------------------------------------------------------------------------------------------------
dnf install -y -q docker xfsprogs
systemctl enable --now docker

mount_disk() {   # mount_disk DEVICE DIR LABEL: format if empty, mount
  for _ in $(seq 120); do [ -e "$1" ] && break; sleep 5; done
  [ -e "$1" ] || { log "disk $1 never appeared"; return 1; }
  blkid "$1" >/dev/null || mkfs.xfs -q -L "$3" "$1"
  mkdir -p "$2"
  mountpoint -q "$2" || mount -o noatime "$1" "$2"
}
mount_disk /dev/sdh "$SCRATCH" egscratch   # scratch EBS from the launch (deleted with the VM); AL2023 links /dev/sdh
mount_disk "/dev/disk/by-id/nvme-Amazon_Elastic_Block_Store_${OSM_VOLUME_ID/-/}" /osm egosm   # the volume we keep
[ ! -e /osm/pgdata ] || { log "/osm/pgdata exists: refusing to import into a used volume"; exit 1; }
mkdir -p "$SCRATCH/pbf"

MEM_MB=$(awk '/MemTotal/ {printf "%d", $2 / 1024}' /proc/meminfo)
CPUS=$(nproc)
SHARED_MB=$((MEM_MB / 16))
CACHE_MB=$((MEM_MB / 2))   # osm2pgsql node cache: the US needed ~11 GB for 1.6 B nodes (docs/ms2/geo.md)
log "build $BUILD_ID on $(cat /sys/devices/virtual/dmi/id/product_name 2>/dev/null || echo '?') $CPUS CPUs, $MEM_MB MB"

docker build -q -t osm-tools "$KIT" >/dev/null   # infra/geo/Dockerfile: osm2pgsql 2.x, osmium, gdal, psql
tools() { docker run --rm -i --network host -e PGHOST=127.0.0.1 -e PGPORT=5432 -e PGUSER=osm_admin -e PGDATABASE=osm \
  -e PGPASSWORD="$PG_ADMIN_PW" -e OSM_READER_PASSWORD="$READER_PW" -v "$SCRATCH:$SCRATCH" -v "$KIT:/kit:ro" -w "$SCRATCH" \
  osm-tools "$@"; }
psql_admin() { tools psql -X -v ON_ERROR_STOP=1 "$@"; }

# --- download ------------------------------------------------------------------------------------------------------
if [ -z "${EXTRACTS:-}" ]; then EXTRACTS=$(grep -v '^#' "$KIT/extracts.txt" | awk 'NF {print $1}'); fi
download_one() {   # download_one PATH (e.g. europe/germany): the dated file behind <path>-latest.osm.pbf, md5-checked
  local p=$1 f url dir md5 want name got
  f="$SCRATCH/pbf/${p//\//_}.osm.pbf"
  # Geofabrik redirects its big files to a mirror (GWDG) that has the .md5 when download.geofabrik.de 404s it.
  url=$(curl -fsSIL --retry 5 -o /dev/null -w '%{url_effective}' "$GEOFABRIK/$p-latest.osm.pbf")
  dir=${url%/*}
  md5=$(curl -fsSL --retry 5 "$url.md5" || curl -fsSL --retry 5 "$GEOFABRIK/$p-latest.osm.pbf.md5" || true)
  want=$(awk '{print $1}' <<<"$md5")
  name=$(awk '{print $2}' <<<"$md5")   # e.g. north-america-261026.osm.pbf: md5 and file stay one snapshot
  [ -n "$want" ] && [ -n "$name" ] || { log "no md5 for $p ($url)"; return 1; }
  # The dated name keeps md5 and file one snapshot; a mirror without dated files gets the "latest" URL instead.
  curl -fsSL --retry 5 --retry-delay 30 -R -o "$f" "$dir/$name" ||
    curl -fsSL --retry 5 --retry-delay 30 -R -o "$f" "$url"
  got=$(md5sum "$f" | awk '{print $1}')
  [ "$got" = "$want" ] || { log "md5 mismatch for $p ($name): got $got, want $want"; return 1; }
  echo "$p $(stat -c %s "$f") $got" >>"$SCRATCH/sources.txt"
}
do_download() {
  : >"$SCRATCH/sources.txt"
  export -f download_one log; export SCRATCH GEOFABRIK
  # 4 at a time: Geofabrik asks for moderate use; the big files dominate anyway. Up to 3 rounds for the ones that
  # failed (mirror hiccups, a file replaced while we read it: the md5 no longer matches).
  local round missing
  for round in 1 2 3; do
    missing=$(printf '%s\n' $EXTRACTS | grep -vxFf <(awk '{print $1}' "$SCRATCH/sources.txt") || true)
    [ -n "$missing" ] || break
    [ "$round" = 1 ] || { log "download round $round for: $(echo $missing)"; sleep 120; }
    printf '%s\n' $missing | xargs -P 4 -I{} bash -c 'download_one "$1"' _ {} || true
  done
  [ "$(wc -l <"$SCRATCH/sources.txt")" = "$(printf '%s\n' $EXTRACTS | wc -l)" ] || { log "some downloads failed"; return 1; }
  sort -o "$SCRATCH/sources.txt" "$SCRATCH/sources.txt"
  log "downloaded $(awk '{s += $2} END {printf "%.1f GB", s / 1e9}' "$SCRATCH/sources.txt") in $(wc -l <"$SCRATCH/sources.txt") files"
}

do_merge() {
  # Extracts overlap at borders (and IE/GB, FR/GF); merge keeps one copy of each object version. The extracts are
  # not all from the same day (Geofabrik builds them one by one), so an object edited in between is in the merge
  # twice, with two versions, and osm2pgsql refuses that ("Input data is not ordered: node id ... appears more than
  # once", build 20261027T2113Z). time-filter without a time keeps the newest version of each object.
  local n
  n=$(ls "$SCRATCH"/pbf/*.osm.pbf | wc -l)
  if [ "$n" = 1 ]; then mv "$SCRATCH"/pbf/*.osm.pbf "$SCRATCH/merged.osm.pbf"; return; fi
  tools osmium merge --overwrite -o "$SCRATCH/versions.osm.pbf" "$SCRATCH"/pbf/*.osm.pbf
  rm -f "$SCRATCH"/pbf/*.osm.pbf
  tools osmium time-filter --overwrite -o "$SCRATCH/merged.osm.pbf" "$SCRATCH/versions.osm.pbf"
  rm -f "$SCRATCH/versions.osm.pbf"
  ls -l "$SCRATCH/merged.osm.pbf"
  # osm2pgsql needs one version per object, ordered; check the whole file now (~10 min) rather than hours into the
  # import, where a duplicate way or relation would surface.
  tools osmium fileinfo -e -j "$SCRATCH/merged.osm.pbf" | python3 -c '
import json, sys
d = json.load(sys.stdin)["data"]
print("merged:", d["count"], "ordered:", d["objects_ordered"], "multiple versions:", d["multiple_versions"])
sys.exit(0 if d["objects_ordered"] and not d["multiple_versions"] else 1)'
}

do_upload_pbf() {
  [ "${UPLOAD_PBF:-1}" = 1 ] || return 0
  aws s3 cp --only-show-errors "$SCRATCH/merged.osm.pbf" "$PREFIX/merged.osm.pbf"
}

# --- Postgres on the kept volume -------------------------------------------------------------------------------------
start_pg() {
  # Import settings (osm2pgsql manual, "Tuning the PostgreSQL server"): a crash only means a rebuild, so no fsync and
  # no WAL beyond the minimum. The clean stop at the end writes everything out.
  docker run -d --name osm-pg --shm-size "$((SHARED_MB / 1024 + 2))g" \
    -e POSTGRES_USER=osm_admin -e POSTGRES_DB=osm -e POSTGRES_PASSWORD="$PG_ADMIN_PW" \
    -e PGDATA=/var/lib/postgresql/pgdata -v "$SCRATCH/pg":/var/lib/postgresql \
    -p 127.0.0.1:5432:5432 "$PG_IMAGE" postgres \
    -c shared_buffers="${SHARED_MB}MB" -c work_mem=256MB -c maintenance_work_mem=16GB -c autovacuum_work_mem=2GB \
    -c wal_level=minimal -c max_wal_senders=0 -c checkpoint_timeout=60min -c max_wal_size=50GB \
    -c fsync=off -c full_page_writes=off -c synchronous_commit=off -c random_page_cost=1.1 \
    -c effective_io_concurrency=200 -c max_worker_processes="$CPUS" -c max_parallel_workers="$CPUS" \
    -c max_parallel_maintenance_workers=8 -c jit=off >/dev/null
  for _ in $(seq 150); do docker logs osm-pg 2>&1 | grep -q 'init process complete' && break; sleep 2; done
  for _ in $(seq 60); do docker exec osm-pg pg_isready -U osm_admin -q && break; sleep 2; done
  docker exec osm-pg pg_isready -U osm_admin
}

do_osm2pgsql() {
  # Node locations: in-memory cache first, flat-node file on scratch for the rest (--drop deletes it at the end).
  tools osm2pgsql --create --slim --drop --flat-nodes "$SCRATCH/nodes.bin" --cache "$CACHE_MB" \
    --number-processes "$CPUS" --output flex --style /kit/earthgrep-osm.lua \
    --log-level info --log-progress false "$SCRATCH/merged.osm.pbf"
  rm -f "$SCRATCH/nodes.bin"
}

do_indexes() {
  # The three tables' indexes are independent: build them side by side.
  local t pids=()
  for t in osm_polygons osm_points osm_lines; do
    sed -n "/^CREATE INDEX IF NOT EXISTS ${t}_tags_gin/p" "$KIT/indexes.sql" |
      sed '1i SET maintenance_work_mem = '"'"'16GB'"'"'; SET max_parallel_maintenance_workers = 8;' |
      psql_admin -f - &
    pids+=($!)
  done
  for p in "${pids[@]}"; do wait "$p"; done
  psql_admin -f /kit/indexes.sql   # IF NOT EXISTS: only the partial key indexes are left to build
}

do_regions() {
  # The 590 region outlines the index is sharded by (US Census states + geoBoundaries, regionsets.py), as GeoJSON
  # via geopandas (Debian's GDAL has no Parquet driver), then into PostGIS.
  docker run --rm -v "$SCRATCH:$SCRATCH" -v "$KIT:/kit:ro" python:3.12-slim bash -c \
    "pip install -q --root-user-action ignore geopandas pyarrow && python -c \"
import geopandas as gpd
g = gpd.read_parquet('/kit/regions.parquet').to_crs(4326)
g[['region', 'country', 'geometry']].to_file('$SCRATCH/regions.geojson', driver='GeoJSON')
print(len(g), 'regions')\""
  tools ogr2ogr -f PostgreSQL "PG:dbname=osm host=127.0.0.1 user=osm_admin" "$SCRATCH/regions.geojson" \
    -nln regions_src -overwrite -t_srs EPSG:4326 -nlt PROMOTE_TO_MULTI -lco GEOMETRY_NAME=geom
  psql_admin -f /kit/regions.sql
}

do_roles() {
  # roles.sql grants for the role that owns the tables; here that is osm_admin, as on the Geo VM.
  psql_admin -f /kit/roles.sql
  [ "$(psql_admin -qAt -c "SELECT count(*) FROM pg_roles WHERE rolname = 'osm_reader'")" = 1 ]
}

do_scopes() {   # regions_parts for set_polygon (scopes.sql)
  psql_admin -f /kit/scopes.sql
}

do_padus() {   # PAD-US (US public land) from s3://<data>/osm/padus/4.1/ (copied there once by hand, see padus.sh)
  if ! aws s3 ls "s3://$BUCKET/osm/padus/4.1/PADUS4_1Geodatabase.zip" >/dev/null; then
    log "PAD-US zip not in s3://$BUCKET/osm/padus/4.1/: skipping (set_polygon's padus strategy will find no table)"
    return 0
  fi
  PSQL="docker run --rm -i --network host -e PGHOST=127.0.0.1 -e PGPORT=5432 -e PGUSER=osm_admin -e PGDATABASE=osm \
-e PGPASSWORD osm-tools psql -X -q" GDAL="docker run --rm -i -v $SCRATCH:$SCRATCH osm-tools" MWM=16GB \
    PGPASSWORD="$PG_ADMIN_PW" bash "$KIT/padus.sh" "$SCRATCH"
  rm -rf "$SCRATCH/padus"
}

do_energy() {   # US energy assets (show's energy filter) from s3://<data>/osm/energy/<version>/ (docs/ms5/energy-capacity.md)
  local v=2026-12
  if ! aws s3 ls "s3://$BUCKET/osm/energy/$v/energy_us.gpkg" >/dev/null; then
    log "energy_us.gpkg not in s3://$BUCKET/osm/energy/$v/: skipping (show's energy filter will warn: no capacity data)"
    return 0
  fi
  PSQL="docker run --rm -i --network host -e PGHOST=127.0.0.1 -e PGPORT=5432 -e PGUSER=osm_admin -e PGDATABASE=osm \
-e PGPASSWORD osm-tools psql -X -q" GDAL="docker run --rm -i -v $SCRATCH:$SCRATCH osm-tools" MWM=16GB ENERGY_VERSION=$v \
    PGPASSWORD="$PG_ADMIN_PW" bash "$KIT/energy.sh" "$SCRATCH"
  rm -rf "$SCRATCH/energy"
}

do_analyze() { tools vacuumdb --analyze --jobs 8 --dbname osm; }

do_check() {
  psql_admin -qAt -F ' ' <<'SQL' | tee "$SCRATCH/sizes.txt"
SELECT relname, n_live_tup, pg_total_relation_size(relid) FROM pg_stat_user_tables ORDER BY 3 DESC;
SELECT 'database', 0, pg_database_size('osm');
SQL
  # The query osm_find sends for one tag in one region, as osm_reader over TCP (password and grants in one go).
  local t0 n
  t0=$(date +%s%N)
  n=$(tools env PGUSER=osm_reader PGPASSWORD="$READER_PW" psql -X -qAt -c \
    "SELECT count(*) FROM osm_polygons WHERE tags @> '{\"leisure\": \"golf_course\"}'")
  log "check: $n golf course polygons, $(( ($(date +%s%N) - t0) / 1000000 )) ms (osm_reader)"
  echo "$n" >"$SCRATCH/check.txt"
}

do_stop() {
  docker exec osm-pg psql -U osm_admin -d osm -qc CHECKPOINT
  docker stop -t 900 osm-pg >/dev/null
  docker logs --tail 5 osm-pg
  docker rm osm-pg >/dev/null
  du -sh "$SCRATCH/pg/pgdata"
}

do_copy() {
  # Postgres builds on the scratch disk: clustering rewrites each table while the old copy is still there (the 28 Oct
  # build peaked at 576 GB for a 378 GB result). Only the finished database goes onto the kept volume, which can
  # then be sized for the result (500 GB) instead of the peak.
  cp -a "$SCRATCH/pg/pgdata" /osm/pgdata
  du -sh /osm/pgdata
  sync
  umount /osm
}

do_report() {
  python3 - "$BUILD_ID" "$SCRATCH" "$PG_IMAGE" "$(cat "$KIT/COMMIT" 2>/dev/null || echo unknown)" "$OSM_VOLUME_ID" \
    >"$SCRATCH/report.json" <<'PY'
import json, sys
build, scratch, image, commit, volume = sys.argv[1:]
src = [l.split() for l in open(f"{scratch}/sources.txt") if l.strip()]
sizes = [l.split() for l in open(f"{scratch}/sizes.txt") if l.strip()]
print(json.dumps({
    "build_id": build, "volume_id": volume, "repo_commit": commit, "postgres_image": image,
    "sources": [{"geofabrik": f"https://download.geofabrik.de/{p}-latest.osm.pbf", "bytes": int(b), "md5": m}
                for p, b, m in src],
    "tables": {n: {"rows_estimate": int(r), "bytes": int(b)} for n, r, b in sizes},
    "golf_course_polygons": int(open(f"{scratch}/check.txt").read().strip() or 0),
    "phases": [json.loads(l) for l in open(f"{scratch}/phases.jsonl")],
    "license": "ODbL 1.0, (c) OpenStreetMap contributors",
}, indent=2))
PY
  aws s3 cp --quiet "$SCRATCH/report.json" "$PREFIX/report.json"
}

secret() { aws secretsmanager get-secret-value --region "$REGION" --secret-id "$1" --query SecretString --output text; }
READER_PW=$(secret earthgrep/shared/OSM_READER_PASSWORD)
# The superuser only ever connects from inside the box (docker exec, local socket); its password is thrown away.
PG_ADMIN_PW=$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')
: >"$SCRATCH/phases.jsonl"

phase download do_download
phase merge do_merge
phase upload-pbf do_upload_pbf
phase start-pg start_pg
phase osm2pgsql do_osm2pgsql
phase indexes do_indexes
phase regions do_regions
phase roles do_roles
phase scopes do_scopes
phase padus do_padus
phase energy do_energy
phase analyze do_analyze
phase check do_check
phase stop do_stop
phase copy do_copy
do_report
log "build $BUILD_ID done"
