#!/usr/bin/env bash
# A local PostGIS with the Rhode Island extract, built like the Geo VM (same flex style, indexes, regions, roles),
# for the PostGIS tests of earthgrep_tools.osm_find. Needs docker; takes ~2 min.
#   src/tools/tests/postgis_ri.sh
#   EARTHGREP_TEST_OSM_DSN=postgresql://osm_reader:dev-only-reader@127.0.0.1:5433/osm uv run pytest src/tools -m postgis
#   docker compose --profile geo down -v              (removes it again, incl. the geo-data volume)
set -euo pipefail
cd "$(dirname "$0")/../../.."
DATA=data/geo-test
mkdir -p "$DATA"
RI=https://download.geofabrik.de/north-america/us/rhode-island-latest.osm.pbf
CENSUS=https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_5m.zip
[ -s "$DATA/rhode-island-latest.osm.pbf" ] || curl -4 -fsSL -o "$DATA/rhode-island-latest.osm.pbf" "$RI"
[ -s "$DATA/cb_2024_us_state_5m.zip" ] || curl -4 -fsSL -o "$DATA/cb_2024_us_state_5m.zip" "$CENSUS"

dc() { docker compose --profile geo --profile geo-jobs "$@"; }
tools() { dc run --rm -T -v "$PWD/$DATA:/mnt/geo" osm-tools "$@"; }
psql_admin() { dc exec -T postgis psql -qX -v ON_ERROR_STOP=1 -U osm_admin -d osm "$@"; }

dc build -q osm-tools
dc up -d --wait postgis
# No flat-node file for a small extract: the node cache in RAM is enough (the VM uses --flat-nodes for the US).
tools osm2pgsql --database osm --user osm_admin --host postgis --create --slim --cache 2000 \
  --output flex --style /geo/earthgrep-osm.lua --log-progress false /mnt/geo/rhode-island-latest.osm.pbf
psql_admin -f - <infra/geo/indexes.sql
tools ogr2ogr -f PostgreSQL "PG:dbname=osm host=postgis user=osm_admin" /vsizip//mnt/geo/cb_2024_us_state_5m.zip \
  -nln regions_census -overwrite -t_srs EPSG:4326 -nlt PROMOTE_TO_MULTI -lco GEOMETRY_NAME=geom
psql_admin -f - <infra/geo/regions.sql
OSM_READER_PASSWORD=dev-only-reader dc exec -T -e OSM_READER_PASSWORD postgis \
  psql -qX -v ON_ERROR_STOP=1 -U osm_admin -d osm -f - <infra/geo/roles.sql
psql_admin -c 'VACUUM ANALYZE'
psql_admin -c "SELECT 'polygons', count(*) FROM osm_polygons UNION ALL SELECT 'points', count(*) FROM osm_points
               UNION ALL SELECT 'lines', count(*) FROM osm_lines UNION ALL SELECT 'regions', count(*) FROM regions"
echo "ready: EARTHGREP_TEST_OSM_DSN=postgresql://osm_reader:dev-only-reader@127.0.0.1:5433/osm"
