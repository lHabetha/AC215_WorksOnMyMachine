#!/usr/bin/env bash
# Service accounts for the serving VMs (idempotent). Least privilege:
#   eg-core-sa: read the bucket; create objects only under backups/ (IAM condition); write logs + metrics.
#   eg-app-sa:  create objects only under traces/ (agent traces, IAM condition), no reads; write logs + metrics.
set -euo pipefail
source "$(dirname "$0")/config.sh"

ensure_sa() {
  local name=$1 desc=$2
  if ! gc iam service-accounts describe "$name@$PROJECT.iam.gserviceaccount.com" >/dev/null 2>&1; then
    gc iam service-accounts create "$name" --display-name "$desc"
  fi
}
ensure_sa eg-core-sa "Earthgrep Core VM (data + search)"
ensure_sa eg-app-sa "Earthgrep App VMs (api, agents, tunnel)"

for sa in "$CORE_SA" "$APP_SA"; do
  for role in roles/logging.logWriter roles/monitoring.metricWriter; do
    gc projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$sa" --role "$role" \
      --condition None >/dev/null
  done
done

# Bucket: the bucket uses uniform bucket-level access, so a conditional binding can limit writes to backups/.
gc storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$CORE_SA" \
  --role roles/storage.objectViewer --condition None >/dev/null
gc storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$CORE_SA" \
  --role roles/storage.objectCreator \
  --condition "title=backups-only,expression=resource.name.startsWith(\"projects/_/buckets/$BUCKET/objects/backups/\")" \
  >/dev/null

# Agent traces (src/agents/earthgrep_agents/trace.py): the App VMs create gs://$BUCKET/traces/YYYY/MM/DD/<job>.jsonl.gz,
# nothing else (no read, no overwrite, no delete).
gc storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$APP_SA" \
  --role roles/storage.objectCreator \
  --condition "title=traces-only,expression=resource.name.startsWith(\"projects/_/buckets/$BUCKET/objects/traces/\")" \
  >/dev/null

echo "IAM ok: $CORE_SA (bucket read, create under backups/), $APP_SA (create under traces/); both logs + metrics writer"
