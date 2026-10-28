#!/usr/bin/env bash
# End-to-end on a laptop: the `make up` stack (laptop overlay: fake agent, dev password "dev"), then one query through
# the public API exactly as the browser does it: POST /session (first admin on a fresh stack), POST /jobs, poll GET /jobs/{id}?after= until done.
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
  -c "SELECT status || ' ' || jsonb_array_length(sites->'features') || ' ' || cost_usd || ' ' || coalesce(user_id, 'no-user') \
  FROM query_runs ORDER BY id DESC LIMIT 1")
echo "query_runs: $row"
case "$row" in done\ *) ;; *) echo "no query_runs row"; exit 1 ;; esac
case "$row" in *no-user) echo "query_runs row has no user_id"; exit 1 ;; esac
# ... with its event list, and the agent trace (agent_traces row + the gzipped JSONL file inside the worker)
tr=$("${DC[@]}" exec -T postgres psql -U earthgrep -d earthgrep -tA -c "SELECT t.trace_uri || ' ' || t.prompt_version || ' ' || \
  jsonb_array_length(q.events) FROM agent_traces t JOIN query_runs q USING (job_id) ORDER BY t.created_at DESC LIMIT 1")
echo "agent_traces: $tr"
uri=${tr%% *}
[ -n "$uri" ] || { echo "no agent_traces row"; exit 1; }
"${DC[@]}" exec -T agents python -c "import gzip, json, sys; l = gzip.open(sys.argv[1]).read().splitlines(); \
print('trace lines:', len(l), json.loads(l[0])['type'], json.loads(l[-1])['type'])" "$uri"
echo "e2e passed"
