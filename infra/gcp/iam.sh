#!/usr/bin/env bash
# Service accounts for the serving VMs (idempotent). Least privilege:
#   eg-core-sa: read the bucket; create objects only under backups/ (IAM condition); write logs + metrics.
#   eg-app-sa:  create objects only under traces/ (agent traces), read objects only under imagery/ (NAIP footprint
#               index); both by IAM condition. Write logs + metrics.
#   eg-geo-sa:  read the bucket; create objects only under osm/ (IAM condition); write logs + metrics.
set -euo pipefail
source "$(dirname "$0")/config.sh"

ensure_sa() {
  local name=$1 desc=$2
  if ! gc iam service-accounts describe "$name@$PROJECT.iam.gserviceaccount.com" >/dev/null 2>&1; then
    gc iam service-accounts create "$name" --display-name "$desc"
    # A new account takes a few seconds before IAM policies accept it as a member.
    for _ in $(seq 30); do
      gc projects get-iam-policy "$PROJECT" >/dev/null 2>&1 &&
        gc iam service-accounts get-iam-policy "$name@$PROJECT.iam.gserviceaccount.com" >/dev/null 2>&1 && break
      sleep 2
    done
    sleep 10
  fi
}
ensure_sa eg-core-sa "Earthgrep Core VM (data + search)"
ensure_sa eg-app-sa "Earthgrep App VMs (api, agents, tunnel)"
ensure_sa eg-geo-sa "Earthgrep Geo VM (PostGIS, OpenStreetMap)"

for sa in "$CORE_SA" "$APP_SA" "$GEO_SA"; do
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
gc storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$GEO_SA" \
  --role roles/storage.objectViewer --condition None >/dev/null
gc storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$GEO_SA" \
  --role roles/storage.objectCreator \
  --condition "title=osm-only,expression=resource.name.startsWith(\"projects/_/buckets/$BUCKET/objects/osm/\")" \
  >/dev/null

# Agent traces (src/agents/earthgrep_agents/trace.py): the App VMs create gs://$BUCKET/traces/YYYY/MM/DD/<job>.jsonl.gz,
# nothing else (no read, no overwrite, no delete).
gc storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$APP_SA" \
  --role roles/storage.objectCreator \
  --condition "title=traces-only,expression=resource.name.startsWith(\"projects/_/buckets/$BUCKET/objects/traces/\")" \
  >/dev/null

# NAIP footprint index (src/tools/earthgrep_tools/naip.py): the agents download gs://$BUCKET/imagery/naip-index/<file>
# once per process. Read only, only under imagery/.
gc storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$APP_SA" \
  --role roles/storage.objectViewer \
  --condition "title=imagery-read,expression=resource.name.startsWith(\"projects/_/buckets/$BUCKET/objects/imagery/\")" \
  >/dev/null

echo "IAM ok: $CORE_SA (bucket read, create under backups/), $APP_SA (create under traces/, read under imagery/)," \
  "$GEO_SA (bucket read, create under osm/); all logs + metrics writer"
