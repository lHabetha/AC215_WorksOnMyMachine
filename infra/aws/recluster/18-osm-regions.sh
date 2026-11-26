#!/usr/bin/env bash
# Recluster step 18-osm-regions: step 12-osm-regions again under its own name (the runner starts each step name once).
STEP=18-osm-regions exec bash "$(dirname "$0")/12-osm-regions.sh" "$@"
