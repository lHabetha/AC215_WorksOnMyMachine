#!/usr/bin/env bash
# End-to-end on a laptop: the `make up` stack (laptop overlay: fake agent, dev password "dev"), then one query through
# the public API exactly as the browser does it: POST /session, POST /jobs, poll GET /jobs/{id}?after= until done.
#   scripts/e2e_laptop.sh            # up --build, test, down
#   KEEP=1 scripts/e2e_laptop.sh     # leave the stack running afterwards
set -euo pipefail
cd "$(dirname "$0")/.."
DC=(docker compose -f docker-compose.yml -f infra/compose/laptop.yml --profile data --profile worker)
cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then "${DC[@]}" logs --no-color --tail 60 api agents; fi
  [ "${KEEP:-0}" = 1 ] || "${DC[@]}" down --remove-orphans >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT

"${DC[@]}" up -d --build --wait --wait-timeout 300
python3 scripts/e2e_query.py http://localhost:9000 "golf courses in Massachusetts"
# the worker logged the job in Postgres (query_runs, created by the API's migration at start-up)
row=$("${DC[@]}" exec -T postgres psql -U earthgrep -d earthgrep -tA \
  -c "SELECT status || ' ' || jsonb_array_length(sites->'features') || ' ' || cost_usd FROM query_runs ORDER BY id DESC LIMIT 1")
echo "query_runs: $row"
case "$row" in done\ *) ;; *) echo "no query_runs row"; exit 1 ;; esac
echo "e2e passed"
