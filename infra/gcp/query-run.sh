#!/usr/bin/env bash
# Print query_runs rows from Postgres on eg-core as JSON (one per line), over IAP SSH. No secrets involved.
#   infra/gcp/query-run.sh JOB_ID [JOB_ID...]      those jobs
#   infra/gcp/query-run.sh --last N                the newest N jobs
set -euo pipefail
source "$(dirname "$0")/config.sh"
if [ "${1:-}" = --last ]; then
  where="ORDER BY id DESC LIMIT ${2:?N}"
else
  ids=$(printf "'%s'," "$@" | tr -cd "a-zA-Z0-9',")
  where="WHERE job_id IN (${ids%,}) ORDER BY id"
fi
on_vm "$CORE_VM" "cd /opt/earthgrep/repo && sudo docker compose exec -T postgres psql -U earthgrep -d earthgrep -tA \
  -c \"SELECT row_to_json(q) FROM query_runs q $where\"" 2>/dev/null
