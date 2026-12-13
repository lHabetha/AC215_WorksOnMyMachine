#!/usr/bin/env bash
# Load US energy assets (capacity MW/MWh, build year, footprint) into the OSM database: tables energy_assets,
# energy_osm_extra, energy_turbines, energy_state_totals, view energy_query and functions energy_solar_mw,
# energy_wind_kw, energy_near (energy.sql). Same pattern as padus.sh: build in schema energy_build, swap into public.
# Needs public.osm_polygons and public.regions (run after the OSM import and the regions phase).
#   energy.sh <workdir>
# Env:
#   PSQL     command that runs psql as the table owner and reads SQL from stdin
#   GDAL     command prefix that runs a GDAL tool with <workdir> mounted at the same path
#   BUCKET   data bucket; energy_us.gpkg must be at s3://$BUCKET/osm/energy/$ENERGY_VERSION/ (built by
#            energy_build.py from public-domain EIA/USGS files; copy it there once, see the energy README)
#   ENERGY_VERSION (default 2026-12)  MWM (default 2GB)
set -euo pipefail
WORK=${1:?usage: energy.sh <workdir>}
: "${PSQL:?}" "${GDAL:?}" "${BUCKET:?}"
ENERGY_VERSION=${ENERGY_VERSION:-2026-12}
MWM=${MWM:-2GB}
HERE=$(cd "$(dirname "$0")" && pwd)
S3=s3://$BUCKET/osm/energy/$ENERGY_VERSION
log() { echo "$(date -u +%FT%TZ) [energy] $*"; }

mkdir -p "$WORK/energy"
cd "$WORK/energy"
if [ -n "${ENERGY_GPKG:-}" ]; then cp "$ENERGY_GPKG" energy_us.gpkg; else
  aws s3 cp --only-show-errors "$S3/energy_us.gpkg" energy_us.gpkg ||
    { log "no $S3/energy_us.gpkg: copy it there first"; exit 1; }
fi
log "energy_us.gpkg: $(du -h energy_us.gpkg | cut -f1)"
echo 'CREATE SCHEMA IF NOT EXISTS energy_build;
DROP TABLE IF EXISTS energy_build.assets_src, energy_build.footprints_src, energy_build.turbines_src, energy_build.state_totals_src;' |
  $PSQL -v ON_ERROR_STOP=1
for pair in assets:assets_src footprints:footprints_src turbines:turbines_src state_totals:state_totals_src; do
  layer=${pair%%:*}; table=${pair##*:}
  $GDAL ogr2ogr -f PGDump /vsistdout/ "$WORK/energy/energy_us.gpkg" "$layer" -nln "$table" -t_srs EPSG:4326 -dim XY \
    -lco SCHEMA=energy_build -lco CREATE_SCHEMA=OFF -lco DROP_TABLE=OFF -lco GEOMETRY_NAME=geom \
    -lco SPATIAL_INDEX=NONE -lco SRID=4326 -lco FID=fid | $PSQL -v ON_ERROR_STOP=1 >/dev/null
  log "loaded $layer into energy_build.$table"
done
$PSQL -v ON_ERROR_STOP=1 -v mwm="$MWM" -v energy_version="$ENERGY_VERSION" <"$HERE/energy.sql"
echo 'DROP SCHEMA IF EXISTS energy_build CASCADE;' | $PSQL -v ON_ERROR_STOP=1
log "done"
