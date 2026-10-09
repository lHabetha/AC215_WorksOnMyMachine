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
python3 -c 'import json, sys; h = json.loads(sys.argv[1]); assert h["status"] == "ok" and set(h["deps"].values()) == {"ok"}, h' "$health"
# Search is still a stub: it must answer 501 (not 5xx from a crash or a broken proxy).
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST http://localhost:3000/api/search \
  -H 'content-type: application/json' -d '{"seeds": [{"lat": 35.38, "lon": -120.06}]}')
test "$code" = 501 || { echo "unexpected /search status $code"; exit 1; }
echo "smoke test passed"
