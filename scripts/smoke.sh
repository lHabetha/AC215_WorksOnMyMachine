#!/usr/bin/env bash
# Integration smoke test: bring the compose stack up on data/sample, check that the frontend serves the page and
# that the API (through the nginx proxy) reports search and index as healthy. Used by `make smoke` and CI.
set -euo pipefail
cd "$(dirname "$0")/.."

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then docker compose logs --no-color --tail 50; fi
  docker compose down --remove-orphans >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT

docker compose up -d --build --wait --wait-timeout 180

curl -fsS http://localhost:3000/ | grep -q '<title>Earthgrep</title>'
health=$(curl -fsS http://localhost:3000/api/health)
echo "api health: $health"
python3 -c 'import json, sys; h = json.loads(sys.argv[1]); assert h["status"] == "ok", h' "$health"
# The public API v1 answers through the proxy: no session yet, and protected endpoints say 401 in the error format.
curl -fsS http://localhost:3000/api/api/v1/session | grep -q '"authenticated":false'
code=$(curl -s -o /dev/null -w '%{http_code}' http://localhost:3000/api/api/v1/regions)
test "$code" = 401 || { echo "unexpected /api/v1/regions status $code"; exit 1; }
echo "smoke test passed"
