#!/usr/bin/env bash
# Recluster step 12: the OSM database's region outlines for the new regions, on the data box (runner.sh, go/12-osm-regions):
#   12-osm-regions.sh
# The monthly OSM rebuild (infra/aws/osm/osm-rebuild.sh, 1 Dec 2026 3 AM UTC) loads s3://<data>/osm/regions.parquet
# into its `regions` table, which osm_find filters by. That file has the live index's 590 regions. This step writes
# the union of those and step 10's regions file (2025-v1/regions.parquet: minus Romania and Greece, plus the 41
# regions of Iceland, Luxembourg, the Baltics, Slovenia, Slovakia and Ukraine), so OSM serves both the live index and
# the new one: 631 regions. Romania and Greece stay in OSM until a later rebuild after the switch; extra rows only
# cost disk. The old file is kept as osm/regions-590-20261026.parquet. Nothing is deleted.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-12-osm-regions}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
COMMIT=${RC_COMMIT:-unknown}
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
OSM=s3://$BUCKET/osm
wait_for "$RC/2025-v1/regions.parquet" 24
W=$(mktemp -d)
aws s3 cp --only-show-errors "$OSM/regions.parquet" "$W/live.parquet"
aws s3 cp --only-show-errors "$RC/2025-v1/regions.parquet" "$W/new.parquet"
aws s3 ls "$OSM/regions-590-20261026.parquet" >/dev/null 2>&1 \
  || aws s3 cp --only-show-errors "$W/live.parquet" "$OSM/regions-590-20261026.parquet"
docker run --rm -v "$W:/w" python:3.12-slim bash -c 'pip install -q geopandas pyarrow >/dev/null 2>&1 && python -c "
import geopandas as gpd, pandas as pd
live = gpd.read_parquet(\"/w/live.parquet\")
new = gpd.read_parquet(\"/w/new.parquet\").to_crs(live.crs)
add = new[~new.region.isin(live.region)].copy()
for c in live.columns:  # v1 regions file has no name column (regions.sql sets name = id anyway)
    if c not in add.columns:
        add[c] = add[\"region\"] if c == \"name\" else None
add = add[live.columns]
u = gpd.GeoDataFrame(pd.concat([live, add], ignore_index=True), crs=live.crs).sort_values(\"region\")
assert u.region.is_unique and len(add) == 41, (len(add), u.region.duplicated().sum())
u.to_parquet(\"/w/union.parquet\")
print(len(live), \"live +\", len(add), \"added =\", len(u), \"regions,\", u.country.nunique(), \"countries\")
"'
aws s3 cp --only-show-errors "$W/union.parquet" "$OSM/regions.parquet"
log "osm/regions.parquet: union written ($COMMIT); old file at osm/regions-590-20261026.parquet"
rm -rf "$W"
