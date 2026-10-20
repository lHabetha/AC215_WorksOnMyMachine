#!/usr/bin/env bash
# Firewall for the serving VMs on VPC `default` (idempotent).
#   inbound from the internet: only tcp:22 from Google's IAP range (gcloud compute ssh --tunnel-through-iap)
#   internal: tcp 6379 (Redis), 5432 (Postgres), 9200 (search gate) from tag eg-app to tag eg-core
#             tcp 5432 (PostGIS, OpenStreetMap) from tag eg-app to tag eg-geo
# It also deletes the auto-created default-allow-ssh / default-allow-rdp rules if they are open to 0.0.0.0/0.
# default-allow-internal (10.128.0.0/9 = this VPC's range) and default-allow-icmp are left alone; see infra/README.md.
set -euo pipefail
source "$(dirname "$0")/config.sh"

ensure_rule() {
  local name=$1; shift
  if gc compute firewall-rules describe "$name" >/dev/null 2>&1; then
    echo "exists: $name"
  else
    gc compute firewall-rules create "$name" --network "$NETWORK" --direction INGRESS "$@"
  fi
}

ensure_rule eg-allow-iap-ssh --allow tcp:22 --source-ranges 35.235.240.0/20 \
  --description "SSH only through IAP TCP forwarding (all VMs)"
ensure_rule eg-allow-app-to-core --allow tcp:6379,tcp:5432,tcp:9200 --source-tags eg-app --target-tags eg-core \
  --description "App VMs -> Core VM: Redis, Postgres, search gate"
ensure_rule eg-allow-app-to-geo --allow tcp:5432 --source-tags eg-app --target-tags eg-geo \
  --description "App VMs -> Geo VM: PostGIS (OpenStreetMap, read-only role)"

for rule in default-allow-ssh default-allow-rdp; do
  src=$(gc compute firewall-rules describe "$rule" --format 'value(sourceRanges.list())' 2>/dev/null || true)
  if [ "$src" = "0.0.0.0/0" ]; then
    gc compute firewall-rules delete "$rule"
    echo "deleted: $rule (was open to 0.0.0.0/0)"
  fi
done

gc compute firewall-rules list --filter "network~/$NETWORK\$" \
  --format "table(name,direction,sourceRanges.list(),sourceTags.list(),allowed[].map().firewall_rule().list(),targetTags.list())"
