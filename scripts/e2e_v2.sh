#!/usr/bin/env bash
# CP2 end to end on a laptop (P40b): the `make up` stack with the v2 overlay (AGENT_HARNESS=v2, scripted model, fakes),
# then one message through the public API and the rule checks on its events, chat rows and ledger rows
# (scripts/e2e_v2.py, earthgrep_agents.v2.evals.rules). Needs `make sync` (the checks import earthgrep_agents).
#   scripts/e2e_v2.sh                                  # up --build, the CP2 message, down
#   KEEP=1 scripts/e2e_v2.sh                           # leave the stack running (then open :3000/app2)
#   scripts/e2e_v2.sh --text "solar farms in Kenya" --expect cant_answer
set -euo pipefail
cd "$(dirname "$0")/.."
DC=(docker compose -f docker-compose.yml -f infra/compose/laptop.yml -f infra/compose/laptop-v2.yml
  --profile data --profile worker)
cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then "${DC[@]}" logs --no-color --tail 80 api agents; fi
  [ "${KEEP:-0}" = 1 ] || "${DC[@]}" down --remove-orphans >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT

"${DC[@]}" up -d --build --wait --wait-timeout 300
psql="${DC[*]} exec -T postgres psql -U earthgrep -d earthgrep -tA -c"
uv run python -u scripts/e2e_v2.py http://localhost:9000 --psql "$psql" "$@"
# the rows themselves (0004, 0005) for the newest chat: a user and a finished agent message, and agent_steps
q() { "${DC[@]}" exec -T postgres psql -U earthgrep -d earthgrep -tA -c "$1"; }
last="(SELECT chat_id FROM messages ORDER BY created_at DESC LIMIT 1)"
rows=$(q "SELECT count(*) FILTER (WHERE role = 'user') || ' ' || count(*) FILTER (WHERE role = 'agent' AND kind IS NOT NULL) \
  FROM messages WHERE chat_id = $last")
echo "user/agent messages: $rows"
[ "$rows" = "1 1" ] || { echo "want 1 user message and 1 finished agent message"; exit 1; }
steps=$(q "SELECT count(*) FROM agent_steps WHERE chat_id = $last")
echo "agent_steps: $steps"
[ "$steps" -gt 0 ] || { echo "no agent_steps rows"; exit 1; }
echo "e2e v2 passed"
