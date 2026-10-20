#!/usr/bin/env bash
# Point osm_find on the App VMs at the Geo VM's PostGIS (docs/ms2/geo.md, "Connect"), or back to Overpass.
#   infra/gcp/connect-geo.sh BRANCH          1. EARTHGREP_OSM_DSN (role osm_reader, host = eg-geo's internal IP) into
#                                               /opt/earthgrep/.env on every App VM; assembled on eg-geo and piped
#                                               VM -> VM, never printed
#                                            2. EARTHGREP_OSM_BACKEND=postgis there
#                                            3. infra/gcp/deploy.sh <app-vm> BRANCH on every App VM (pull, build, up)
#                                            4. one osm_find smoke query in each agents container; exit 1 unless
#                                               PostGIS answered on every App VM
#   infra/gcp/connect-geo.sh --rollback      EARTHGREP_OSM_BACKEND=overpass + deploy-vm.sh --up (no pull, no build),
#                                            then the smoke query again (now answered by Overpass); the DSN stays
# BRANCH must contain src/tools/earthgrep_tools/osm_pg.py (ms2/geo merged) and infra/; older code ignores both settings.
set -euo pipefail
source "$(dirname "$0")/config.sh"
ARG=${1:?usage: connect-geo.sh BRANCH | --rollback}

# remote VM SCRIPT [ARG...]: run SCRIPT with bash as root on VM. The script travels base64-encoded in the command
# line, so this function's stdin reaches the script (values are piped in, never put in argv).
remote() {
  local vm=$1 b64
  b64=$(printf '%s' "$2" | base64 | tr -d '\n')
  shift 2
  on_vm "$vm" "sudo bash -c \"\$(echo $b64 | base64 -d)\" remote $*"
}

# KEY from the first line of stdin into /opt/earthgrep/.env (the format of vm/set-secret.sh, whose installed copy
# may predate these names).
SET_ENV=$(cat <<'EOF'
set -euo pipefail
K=$1
IFS= read -r V || true
[ -n "$V" ] || { echo "empty value for $K" >&2; exit 2; }
[[ "$V" != *"'"* ]] || { echo "quote in the value of $K" >&2; exit 2; }
F=/opt/earthgrep/.env
T=$(mktemp /opt/earthgrep/.env.XXXXXX)
{ grep -v "^$K=" "$F" || true; printf "%s='%s'\n" "$K" "$V"; } >"$T"
chmod 600 "$T" && mv "$T" "$F"
echo "$(hostname): $K written (${#V} chars)"
EOF
)

# On eg-geo: the reader DSN on stdout, only into a pipe.
GEO_DSN=$(cat <<'EOF'
set -euo pipefail
[ ! -t 1 ] || { echo "refusing to print the DSN to a terminal" >&2; exit 2; }
get() { sed -n "s/^$1=//p" /opt/earthgrep/.env | tail -n 1 | sed -e "s/^'\(.*\)'\$/\1/"; }
pw=$(get OSM_READER_PASSWORD); ip=$(get GEO_INTERNAL_IP)
[ -n "$pw" ] && [ -n "$ip" ] || { echo "OSM_READER_PASSWORD or GEO_INTERNAL_IP missing on $(hostname)" >&2; exit 2; }
printf 'postgresql://osm_reader:%s@%s:5432/osm?connect_timeout=5&application_name=earthgrep-tools\n' "$pw" "$ip"
EOF
)

# In the agents container of an App VM: one osm_find through earthgrep_tools with the container's settings.
SMOKE=$(cat <<'EOF'
cd /opt/earthgrep/repo
docker compose exec -T agents python - <<'PY'
import asyncio

import earthgrep_tools as t

r = asyncio.run(t.osm_find(["leisure=golf_course"], region="US-MA", limit=3))
print("SMOKE", getattr(r, "backend", "old-code"), "fallback=" + str(getattr(r, "fallback", None)), f"{r.ms} ms |", r.summary())
PY
EOF
)

smoke_all() {  # prints one SMOKE line per App VM; returns 1 unless every line says $1 without a fallback
  local want=$1 vm out bad=0
  for vm in "${APP_VMS[@]}"; do
    out=$(remote "$vm" "$SMOKE" 2>&1 | grep '^SMOKE' || true)
    echo "$vm: ${out:-no answer}"
    [[ "$out" == "SMOKE $want fallback=None"* ]] || bad=1
  done
  return $bad
}

if [ "$ARG" = --rollback ]; then
  for vm in "${APP_VMS[@]}"; do
    echo overpass | remote "$vm" "$SET_ENV" EARTHGREP_OSM_BACKEND
    on_vm "$vm" "sudo /opt/earthgrep/repo/infra/gcp/vm/deploy-vm.sh --up" | tail -n 4
  done
  smoke_all overpass || { echo "rollback smoke: not every App VM answered from Overpass" >&2; exit 1; }
  echo "rolled back: osm_find on ${APP_VMS[*]} uses Overpass"
  exit
fi

BRANCH=$ARG
for vm in "${APP_VMS[@]}"; do
  remote "$GEO_VM" "$GEO_DSN" | remote "$vm" "$SET_ENV" EARTHGREP_OSM_DSN
  echo postgis | remote "$vm" "$SET_ENV" EARTHGREP_OSM_BACKEND
done
for vm in "${APP_VMS[@]}"; do "$(dirname "$0")/deploy.sh" "$vm" "$BRANCH" | tail -n 6; done
if ! smoke_all postgis; then
  echo "SMOKE FAILED: PostGIS did not answer on every App VM. Roll back: infra/gcp/connect-geo.sh --rollback" >&2
  exit 1
fi
echo "connected: osm_find on ${APP_VMS[*]} reads PostGIS on $GEO_VM"
