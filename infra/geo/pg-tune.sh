#!/usr/bin/env bash
# Switch PostGIS on the Geo VM between the import and the serving settings (as root, from /opt/earthgrep/repo):
#   infra/geo/pg-tune.sh import | serving
# ALTER SYSTEM RESET ALL first, so nothing from the other profile survives; then a restart (shared_buffers, wal_level).
set -euo pipefail
cd "$(dirname "$0")/../.."
MODE=${1:?usage: pg-tune.sh import|serving}
CONF=infra/geo/pg-$MODE.conf
[ -f "$CONF" ] || { echo "no $CONF" >&2; exit 2; }
{
  echo "ALTER SYSTEM RESET ALL;"
  sed -e 's/#.*//' "$CONF" | awk -F= 'NF == 2 {gsub(/ /, "", $1); gsub(/^ +| +$/, "", $2); printf "ALTER SYSTEM SET %s = '\''%s'\'';\n", $1, $2}'
} | docker compose exec -T postgis psql -qX -v ON_ERROR_STOP=1 -U osm_admin -d osm -f -
docker compose restart postgis >/dev/null
for _ in $(seq 60); do docker compose exec -T postgis pg_isready -qU osm_admin -d osm && break; sleep 2; done
docker compose exec -T postgis psql -tAqX -U osm_admin -d osm -c \
  "SELECT string_agg(name || '=' || current_setting(name), ' ' ORDER BY name) FROM pg_settings
   WHERE source = 'configuration file' AND sourcefile LIKE '%postgresql.auto.conf'"
