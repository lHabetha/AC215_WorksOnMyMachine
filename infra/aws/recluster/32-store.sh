#!/usr/bin/env bash
# Recluster step 32-store (26 Nov 2026): the change store over run v3, after its gate passed.
STEP=32-store exec bash "$(dirname "$0")/30-store.sh" "$@"
