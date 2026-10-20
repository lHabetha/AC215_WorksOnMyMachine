#!/usr/bin/env bash
# Contract check (frontend contract 6.3): FastAPI's generated spec must not break docs/ms2/api/openapi.yaml and must
# have every path and schema it lists. Needs uv and docker. Used by CI (job "openapi") and `make openapi`.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=$(mktemp -d)
trap 'rm -rf "$OUT"' EXIT
uv run python -m earthgrep_api.openapi_check "$OUT/generated.json"
cp docs/ms2/api/openapi.yaml "$OUT/contract.yaml"
docker run --rm -v "$OUT:/w" tufin/oasdiff:v1.11.7 breaking /w/contract.yaml /w/generated.json --fail-on ERR
echo "openapi: no breaking difference to the contract"
