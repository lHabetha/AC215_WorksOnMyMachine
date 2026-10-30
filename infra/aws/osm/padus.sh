#!/usr/bin/env bash
# Load PAD-US (USGS Protected Areas Database of the United States, public domain) into the OSM database: tables
# padus (padus.sql). Used by build.sh (phase padus, import VM) and scopes-apply.sh (live database).
# Idempotent: builds in schema scopes_build, swaps into public at the end.
#   padus.sh <workdir>
# Env:
#   PSQL     command that runs psql as the table owner and reads SQL from stdin, e.g.
#            "docker exec -i osm-pg psql -X -q -U osm_admin -d osm"
#   GDAL     command prefix that runs a GDAL tool with <workdir> mounted at the same path, e.g.
#            "docker run --rm -i -v /x:/x osm-tools"
#   BUCKET   data bucket; the geodatabase zip must be at s3://$BUCKET/osm/padus/$PADUS_VERSION/
#   PADUS_VERSION (default 4.1)  MWM (default 2GB)
set -euo pipefail
WORK=${1:?usage: padus.sh <workdir>}
: "${PSQL:?}" "${GDAL:?}" "${BUCKET:?}"
PADUS_VERSION=${PADUS_VERSION:-4.1}
# ScienceBase "PAD-US 4.1 Full Inventory Database" serves PADUS4_1Geodatabase.zip (1.5 GB) only through its
# JavaScript file manager (no scriptable URL, checked 29 Oct 2026), so it is copied to S3 once by hand:
#   download it in a browser from https://www.sciencebase.gov/catalog/item/652d4fc5d34e44db0e2ee45e, then
#   aws s3 cp PADUS4_1Geodatabase.zip s3://earthgrep-data-094028239533-usw2/osm/padus/4.1/
MWM=${MWM:-2GB}
HERE=$(cd "$(dirname "$0")" && pwd)
S3=s3://$BUCKET/osm/padus/$PADUS_VERSION
ZIP=PADUS${PADUS_VERSION//./_}Geodatabase.zip
log() { echo "$(date -u +%FT%TZ) [padus] $*"; }

mkdir -p "$WORK/padus"
cd "$WORK/padus"
aws s3 cp --only-show-errors "$S3/$ZIP" "$ZIP" ||
  { log "no $S3/$ZIP: copy it there first (see the top of this script)"; exit 1; }
log "$ZIP: $(du -h "$ZIP" | cut -f1)"
# GDAL reads the geodatabase inside the zip (/vsizip/): no unzip needed.
GDB=$(python3 -c 'import sys, zipfile; print(min({n.split(".gdb/")[0] + ".gdb" for n in zipfile.ZipFile(sys.argv[1]).namelist() if ".gdb/" in n}))' "$ZIP")
GDB=/vsizip/$WORK/padus/$ZIP/$GDB
# The Combined feature class: fee, easement, designation, proclamation and marine records in one layer.
LAYER=$($GDAL ogrinfo -q -ro "$GDB" | grep -o 'PADUS[0-9_]*Combined[A-Za-z_]*' | head -n 1)
[ -n "$LAYER" ] || { log "no Combined layer in $GDB:"; $GDAL ogrinfo -q -ro "$GDB"; exit 1; }
log "layer $LAYER: $($GDAL ogrinfo -so -ro "$GDB" "$LAYER" | grep -E 'Feature Count|^[A-Za-z_]+: ' | paste -sd' ' - | cut -c1-400)"

echo 'CREATE SCHEMA IF NOT EXISTS scopes_build; DROP TABLE IF EXISTS scopes_build.padus_src, scopes_build.padus;' | $PSQL -v ON_ERROR_STOP=1
# PGDump writes SQL (COPY) to stdout: no database login needed beyond $PSQL. Curves -> lines, all multipolygons, 2D.
$GDAL ogr2ogr -f PGDump /vsistdout/ "$GDB" "$LAYER" -nln padus_src -t_srs EPSG:4326 -dim XY \
  -nlt CONVERT_TO_LINEAR -nlt PROMOTE_TO_MULTI \
  -lco SCHEMA=scopes_build -lco CREATE_SCHEMA=OFF -lco DROP_TABLE=OFF -lco GEOMETRY_NAME=geom \
  -lco SPATIAL_INDEX=NONE -lco SRID=4326 | $PSQL -v ON_ERROR_STOP=1 >/dev/null
log "loaded $LAYER into scopes_build.padus_src"
$PSQL -v ON_ERROR_STOP=1 -v mwm="$MWM" -v padus_version="$PADUS_VERSION" <"$HERE/padus.sql"
echo 'DROP SCHEMA IF EXISTS scopes_build;' | $PSQL -v ON_ERROR_STOP=1
log "done"
