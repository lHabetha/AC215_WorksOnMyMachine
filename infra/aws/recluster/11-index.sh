#!/usr/bin/env bash
# Re-run of step 10 (26 Nov 2026): the first start found no regions-old.parquet and stopped before any VM. Same script,
# same output prefix (history/recluster/<year>-v1/), new step name so the runner starts it once more.
STEP=11-index exec bash "$(dirname "$0")/10-index.sh" "$@"
