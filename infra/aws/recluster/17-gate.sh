#!/usr/bin/env bash
# Recluster step 17-gate: step 15-gate again under its own name (the runner starts each step name once).
STEP=17-gate exec bash "$(dirname "$0")/15-gate.sh" "$@"
