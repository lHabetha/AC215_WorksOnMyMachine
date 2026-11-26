#!/usr/bin/env bash
# Recluster step 16-index (26 Nov 2026): step 10 as run v2, from the live regions file (osm/regions.parquet, 590 regions):
# v1 used a test file with only 21 of the kept regions, and its gate failed.
STEP=16-index exec bash "$(dirname "$0")/10-index.sh" "$@"
