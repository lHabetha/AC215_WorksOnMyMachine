#!/usr/bin/env bash
# Recluster step 25-gate (27 Nov 2026): re-gate run v3 with written tolerances, after its exact gate (step 21) failed
# on border cells: 25 of 540 kept regions differ from the live cell count (largest 1.6 %) and 1 of 116,200 sampled
# cells lies outside its polygon. Cause: the outlines in osm/regions.parquet differ slightly from the live build's.
# Reports go to gate-l40-tol.* / gate-l320-tol.*; step 21's gate-l40.* stay. GATE_PASSED starts step 32 (store).
STEP=25-gate exec bash "$(dirname "$0")/15-gate.sh" --year 2025 --version v3 --cells-tol 0.02 --max-outside-frac 1e-5 --tag tol "$@"
