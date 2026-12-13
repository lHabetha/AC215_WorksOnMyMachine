#!/usr/bin/env bash
# Ops step `energy-load <YYYY-MM>` (infra/aws/ops/go): build energy_us.gpkg from the public EIA/USGS files, keep it at
# s3://<data>/osm/energy/<version>/ (the monthly rebuild loads it from there), and load it into the LIVE OSM database
# with energy-apply.sh. Runs ON the data box as root with its instance role (the ops runner's checkout).
# The tables are new (energy_*); nothing that exists is changed, and code that does not ask for them never reads them.
# The build runs in the uv image the app images use, so the box needs only docker. About 10 minutes.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
VERSION=${1:?usage: energy-load.sh <YYYY-MM>}
[[ $VERSION =~ ^20[0-9]{2}-(0[1-9]|1[0-2])$ ]] || { echo "version must be YYYY-MM, got $VERSION" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd)
BUCKET=earthgrep-data-094028239533-usw2
OUT=/osm/work/energy-build-$VERSION
UV_IMAGE=ghcr.io/astral-sh/uv:0.12.24-python3.14-trixie-slim   # as src/*/Dockerfile
log() { echo "$(date -u +%FT%TZ) [energy-load] $*"; }

rm -rf "$OUT"
mkdir -p "$OUT/data"
cp "$HERE/energy_fetch.sh" "$HERE/energy_build.py" "$OUT/"
log "building energy_us.gpkg in $UV_IMAGE"
docker run --rm -v "$OUT:/w" -w /w "$UV_IMAGE" bash -c '
  set -e
  apt-get update -qq && apt-get install -y -qq curl unzip file >/dev/null
  bash energy_fetch.sh data
  uvx --quiet --with geopandas --with pyogrio --with openpyxl --with shapely --with pyproj \
    python -I energy_build.py data energy_us.gpkg'
log "built: $(du -h "$OUT/energy_us.gpkg" | cut -f1); $(head -c 300 "$OUT/energy_us.gpkg.summary.json" | tr -d '\n ')"
if aws s3 cp --only-show-errors "$OUT/energy_us.gpkg" "s3://$BUCKET/osm/energy/$VERSION/energy_us.gpkg"; then
  aws s3 cp --only-show-errors "$OUT/energy_us.gpkg.summary.json" "s3://$BUCKET/osm/energy/$VERSION/summary.json" || true
  log "kept at s3://$BUCKET/osm/energy/$VERSION/"
else
  log "upload to s3://$BUCKET/osm/energy/$VERSION/ failed: loading the local file; the monthly rebuild skips energy until it is there"
fi
ENERGY_GPKG=$OUT/energy_us.gpkg bash "$HERE/energy-apply.sh" --version "$VERSION"
rm -rf "$OUT/data"
log "done"
