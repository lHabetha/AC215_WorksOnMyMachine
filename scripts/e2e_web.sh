#!/usr/bin/env bash
# Browser end to end on a laptop (MS4): the `make up-v2` stack (scripted v2 agent, fake search and checks: no keys,
# no network for the agent), then the Playwright tests in src/frontend/e2e/ drive the real web app at :3000/app2:
# sign up, ask a question, see places on the map and in the list, open one place, a wrong password.
#   scripts/e2e_web.sh             # up --build, the browser tests, down
#   KEEP=1 scripts/e2e_web.sh      # leave the stack running afterwards
#   NO_UP=1 scripts/e2e_web.sh     # the stack is already up (make up-v2): only the tests
# Needs Node 22 and a Chromium for Playwright (`npx playwright install chromium` once, in src/frontend).
# The HTML report lands in src/frontend/playwright-report/, traces of failed tests in src/frontend/test-results/.
set -euo pipefail
cd "$(dirname "$0")/.."
DC=(docker compose -f docker-compose.yml -f infra/compose/laptop.yml -f infra/compose/laptop-v2.yml
  --profile data --profile worker)
cleanup() {
  status=$?
  if [ "$status" -ne 0 ] && [ "${NO_UP:-0}" != 1 ]; then "${DC[@]}" logs --no-color --tail 60 api agents; fi
  [ "${KEEP:-0}" = 1 ] || [ "${NO_UP:-0}" = 1 ] || "${DC[@]}" down --remove-orphans >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT

[ "${NO_UP:-0}" = 1 ] || "${DC[@]}" up -d --build --wait --wait-timeout 300
cd src/frontend
[ -d node_modules ] || npm ci --no-audit --no-fund
npx playwright test "$@"
echo "e2e browser passed"
