#!/usr/bin/env bash
# Verification of the Geo database ON eg-geo (as root, from a checkout of the repo); prints a report on stdout.
#   sudo infra/geo/verify.sh [--warm]       docs/ms2/logs/geo-verify.txt is one such report
# 1. exact row counts and sizes (osm_admin); 2. osm_reader can read but not write; 3. listening sockets;
# 4. unless --warm: drop the page cache and restart PostGIS (cold start); 5. infra/geo/verify.py: timed osm_find
# queries through the real PostGIS backend, in a throwaway uv container on the host network, as osm_reader; then
# infra/geo/compare.py postgis (the totals to set against docs/ms2/logs/geo-compare-overpass.txt).
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
cd "$REPO"
COMPOSE=(docker compose --project-directory /opt/earthgrep/repo)   # the running stack, whatever checkout this is
env_get() { sed -n "s/^$1=//p" /opt/earthgrep/.env | tail -n 1 | sed -e "s/^'\(.*\)'\$/\1/"; }
admin() { "${COMPOSE[@]}" exec -T postgis psql -X -U osm_admin -d osm "$@"; }   # SQL on stdin
OSM_READER_PASSWORD=$(env_get OSM_READER_PASSWORD)
export PGPASSWORD=$OSM_READER_PASSWORD
reader() { "${COMPOSE[@]}" exec -T -e PGPASSWORD postgis psql -X -h 127.0.0.1 -U osm_reader -d osm "$@" </dev/null; }

echo "# Geo database verification on $(hostname), $(date -u +%FT%TZ), repo $(git log -1 --format='%h %s')"
echo; echo "## 1. Rows and sizes"
admin <<'SQL' 2>&1
\timing on
SELECT 'osm_polygons' AS "table", count(*) FROM osm_polygons
UNION ALL SELECT 'osm_points', count(*) FROM osm_points
UNION ALL SELECT 'osm_lines', count(*) FROM osm_lines
UNION ALL SELECT 'regions', count(*) FROM regions;
SELECT osm_type, count(*) FROM osm_polygons GROUP BY 1 ORDER BY 1;
\timing off
SELECT relname AS "table", pg_size_pretty(pg_table_size(relid)) AS data,
       pg_size_pretty(pg_indexes_size(relid)) AS indexes, pg_size_pretty(pg_total_relation_size(relid)) AS total
FROM pg_stat_user_tables ORDER BY pg_total_relation_size(relid) DESC;
SELECT indexrelname AS index, pg_size_pretty(pg_relation_size(indexrelid)) AS size
FROM pg_stat_user_indexes ORDER BY pg_relation_size(indexrelid) DESC;
SELECT pg_size_pretty(pg_database_size('osm')) AS database;
SQL
df -h /mnt/geo; du -sh /mnt/geo/pg /mnt/geo/flat /mnt/geo/osm 2>/dev/null

echo; echo "## 2. Role osm_reader (over TCP, 127.0.0.1)"
reader -tAc "SELECT current_user, current_setting('default_transaction_read_only') AS read_only,
             current_setting('statement_timeout') AS statement_timeout"
reader -tAc "SELECT count(*) AS golf_courses_in_ma FROM osm_polygons
             WHERE tags @> '{\"leisure\": \"golf_course\"}'
               AND ST_Intersects((SELECT geom FROM regions WHERE id = 'US-MA'), ST_PointOnSurface(geom))"
for stmt in "CREATE TABLE eg_should_fail (x int)" "DELETE FROM osm_points WHERE osm_id = 1" \
            "CREATE SCHEMA eg_should_fail"; do
  if out=$(reader -tAc "$stmt" 2>&1); then echo "UNEXPECTED: write succeeded: $stmt"; else echo "denied as expected: $stmt -> ${out##*ERROR:  }"; fi
done
# read-only switched off for the session (a separate -c = a separate transaction): the grants alone must deny it
for stmt in "UPDATE osm_points SET name = 'x' WHERE osm_id = 1" "CREATE TABLE eg_should_fail (x int)" \
            "DROP TABLE osm_points"; do
  if out=$(reader -tA -c "SET default_transaction_read_only = off" -c "$stmt" 2>&1); then
    echo "UNEXPECTED: write succeeded with read-only off: $stmt"
  else echo "denied as expected with read-only off: $stmt -> ${out##*ERROR:  }"; fi
done

echo; echo "## 3. Sockets on 5432 and pg_hba.conf"
ss -ltnp | grep -E ':5432\b' || true
grep -v '^#' /opt/earthgrep/geo_pg_hba.conf

if [ "${1:-}" != --warm ]; then
  echo; echo "## 4. Cold start: drop the page cache, restart PostGIS"
  sync; echo 3 >/proc/sys/vm/drop_caches
  "${COMPOSE[@]}" restart postgis >/dev/null
  for _ in $(seq 60); do "${COMPOSE[@]}" exec -T postgis pg_isready -qU osm_admin -d osm </dev/null && break; sleep 2; done
  echo "restarted at $(date -u +%FT%TZ)"
fi

echo; echo "## 5. osm_find through the PostGIS backend (earthgrep_tools.osm_pg), as osm_reader"
GEO_IP=$(env_get GEO_INTERNAL_IP)
export EARTHGREP_OSM_DSN="postgresql://osm_reader:${OSM_READER_PASSWORD}@127.0.0.1:5432/osm"
docker run --rm --network host -e EARTHGREP_OSM_DSN -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_LINK_MODE=copy \
  -v "$REPO:/repo:ro" -w /repo ghcr.io/astral-sh/uv:0.12.24-python3.14-trixie-slim \
  sh -c 'uv sync -q --frozen --no-dev --package earthgrep-tools && /tmp/venv/bin/python infra/geo/verify.py && echo &&
             /tmp/venv/bin/python infra/geo/compare.py postgis' \
  </dev/null 2>&1 | grep -v -e '"msg": "http'
echo; echo "(internal IP $GEO_IP; App VMs reach PostGIS at $GEO_IP:5432 as osm_reader)"
