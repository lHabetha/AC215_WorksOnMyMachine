#!/usr/bin/env bash
# Recluster step 21-gate (26 Nov 2026): the quality gate of run v3.
STEP=21-gate exec bash "$(dirname "$0")/15-gate.sh" "$@"
