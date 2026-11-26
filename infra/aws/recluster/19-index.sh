#!/usr/bin/env bash
# Recluster step 19-index (26 Nov 2026): step 10 as run v3, from the live regions file (osm/regions-590-20261026.parquet).
# v2 never started: the S3-to-S3 copy of the regions file was denied (object tags), and its RAID setup was still the
# one that left the i4i.32xlarge VMs on the root disk.
STEP=19-index exec bash "$(dirname "$0")/10-index.sh" "$@"
