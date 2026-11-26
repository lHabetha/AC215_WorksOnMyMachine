#!/usr/bin/env bash
# Runs ON an AWS App VM, as root. Deploys one of the two stacks (infra/compose/aws-app.yml):
#   deploy-stack.sh dev <sha>       check out <sha> in /opt/earthgrep/dev/repo, build, up    (dev.earthgrep.com)
#   deploy-stack.sh app <tag>       the same for the app stack with a release tag vYYYY.MM.DD[.n] (app.earthgrep.com)
#   deploy-stack.sh <stack> --boot  redeploy what the stack ran before (boot script; refreshes secrets)
# Runtime: compose (default) or k8s, from /opt/earthgrep/<stack>/RUNTIME (or EG_RUNTIME). With k8s, every VM builds
# the images and imports them into k3s; the k3s server VM then applies them (k8s-apply.sh, infra/k8s/README.md) on
# 127.0.0.1:<EG_K8S_PORT, default the stack's port>. The compose containers of the stack are not touched then:
# `deploy.sh to-k8s` / `to-compose` switch a stack over.
# Release = tag the commit dev runs and deploy that tag to app (infra/aws/app/deploy.sh release does both).
# The app stack shows the "under development" page while it has no release (/opt/earthgrep/app/RELEASE missing).
# Settings that are not secret come from /opt/earthgrep/vm.env (written by the boot script from Pulumi); secrets come
# from AWS Secrets Manager (earthgrep/<shared|app|dev>/<NAME>) into /opt/earthgrep/<stack>/.env (0600), never printed.
set -euo pipefail
STACK=${1:?usage: deploy-stack.sh app|dev <sha|tag>|--boot}
REF=${2:?usage: deploy-stack.sh app|dev <sha|tag>|--boot}
EG=${EG_ROOT:-/opt/earthgrep}   # EG_ROOT/EG_REPO_URL: only for tests on a laptop
DIR=$EG/$STACK
REPO_URL=${EG_REPO_URL:-git@github.com:lHabetha/AC215_WorksOnMyMachine.git}
log() { echo "$(date -u +%FT%TZ) [deploy-stack $STACK] $*"; }

case $STACK in
  app) PORT=9000 REDIS_DB=0 ;;
  dev) PORT=9001 REDIS_DB=1 ;;
  *) echo "stack must be app or dev" >&2; exit 2 ;;
esac
# shellcheck source=/dev/null
source "$EG/vm.env"   # AWS_REGION EG_DATA_HOST EG_SEARCH_HOST EARTHGREP_STORE [EARTHGREP_LAYER]

secret() {   # secret <name> [default]: the SecretString, or the default if the secret has no value yet
  aws secretsmanager get-secret-value --region "$AWS_REGION" --secret-id "$1" --query SecretString --output text \
    2>/dev/null || { [ $# -ge 2 ] && echo "$2"; } || { log "ERROR: secret $1 not readable"; return 1; }
}

# --- which commit -------------------------------------------------------------------------------------------------
mkdir -p "$DIR"
[ -d "$DIR/repo/.git" ] || git clone -q "$REPO_URL" "$DIR/repo"
git -C "$DIR/repo" fetch -q --tags --force origin   # all branches (--force: the remote's tags win): dev may run a PR branch's commit
if [ "$REF" = --boot ]; then
  REF=$(cat "$DIR/$([ "$STACK" = app ] && echo RELEASE || echo DEPLOYED)" 2>/dev/null || true)
elif [ "$STACK" = app ]; then
  [[ $REF =~ ^v20[0-9]{2}\.[01][0-9]\.[0-3][0-9](\.[0-9]+)?$ ]] || { echo "app takes a release tag vYYYY.MM.DD[.n]" >&2; exit 2; }
  echo "$REF" >"$DIR/RELEASE"
fi
SHA=""
[ -z "$REF" ] || SHA=$(git -C "$DIR/repo" rev-parse --verify "$REF^{commit}")
if [ -n "$SHA" ]; then
  git -C "$DIR/repo" checkout -q --detach "$SHA"
  PROFILE=app
else
  [ "$STACK" = app ] || { log "nothing deployed yet: run deploy-stack.sh dev <sha>"; exit 3; }
  # Only for the placeholder files: the commit the VM scripts came from (deploy.sh dev updates it), else main.
  git -C "$DIR/repo" checkout -q --detach "$(git -C "$EG/tools" rev-parse HEAD 2>/dev/null || echo origin/main)"
  PROFILE=placeholder
fi

# --- .env (rewritten on every deploy, so a rotated secret takes effect) ------------------------------------------
# Secrets first, as plain assignments: a missing required secret stops the script here (set -e), before any `up`.
if [ "$PROFILE" = app ]; then
  S_PG=$(secret "earthgrep/$STACK/POSTGRES_PASSWORD")
  S_REDIS=$(secret earthgrep/shared/REDIS_PASSWORD)
  S_SESSION=$(secret "earthgrep/$STACK/EARTHGREP_SESSION_SECRET")
  S_HASH=$(secret "earthgrep/$STACK/EARTHGREP_APP_PASSWORD_HASH" "")   # empty: nobody gets in
  S_SEARCH=$(secret earthgrep/shared/SEARCH_INTERNAL_TOKEN)
  S_KEY=$(secret earthgrep/shared/ANTHROPIC_API_KEY "")
  S_KEY2=$(secret earthgrep/shared/ANTHROPIC_API_KEY_FALLBACK "")
  # Free keys of the Danish and Finnish orthophoto services (earthgrep_tools.ogc); without one the source is skipped
  S_DK=$(secret earthgrep/shared/DATAFORSYNINGEN_TOKEN "")
  S_FI=$(secret earthgrep/shared/MML_API_KEY "")
  # OSM PostGIS on the data box (:5433, infra/aws/osm/README.md); empty = osm_find stays on Overpass.
  S_OSM=$(secret earthgrep/shared/OSM_READER_PASSWORD "")
  # NAIP footprint index for the imagery checks (~6 MB, earthgrep_tools.naip): s3://<data bucket>/imagery/naip-index/
  # -> /opt/earthgrep/data, mounted at /data in the containers. The newest file wins (its name is in every chip_id).
  mkdir -p "$EG/data/imagery/naip-index"
  aws s3 sync --only-show-errors --region "$AWS_REGION" "$EARTHGREP_STORE/imagery/naip-index/" \
    "$EG/data/imagery/naip-index/" || log "WARNING: NAIP index not synced from $EARTHGREP_STORE (imagery checks fail)"
  NAIP_INDEX=$(ls "$EG/data/imagery/naip-index/" | grep '\.parquet$' | sort | tail -n 1 || true)
fi
TMP=$(mktemp "$DIR/.env.XXXXXX")
chmod 600 "$TMP"
q() {   # single quotes: compose never interpolates the `$` in an argon2 hash. Passwords go into URLs: [A-Za-z0-9] only
  case $2 in *"'"* | *$'\n'*) log "ERROR: $1 contains a quote or newline"; exit 1 ;; esac
  printf "%s='%s'\n" "$1" "$2"
}
{
  q COMPOSE_PROJECT_NAME "eg-$STACK"
  q COMPOSE_FILE docker-compose.yml:infra/compose/aws-app.yml
  q COMPOSE_PROFILES "$PROFILE"
  q EG_STACK "$STACK"
  q EG_HTTP_PORT "$PORT"
  q EG_DATA_HOST "$EG_DATA_HOST"
  q EG_SEARCH_HOST "$EG_SEARCH_HOST"
  q EARTHGREP_STORE "$EARTHGREP_STORE"
  q EARTHGREP_LAYER "${EARTHGREP_LAYER:-l40-2025}"
  q EG_DB_NAME "earthgrep_$STACK"
  q EG_DB_USER "earthgrep_$STACK"
  q EG_REDIS_DB "$REDIS_DB"
  if [ "$PROFILE" = app ]; then
    q POSTGRES_PASSWORD "$S_PG"
    q REDIS_PASSWORD "$S_REDIS"
    q EARTHGREP_SESSION_SECRET "$S_SESSION"
    q EARTHGREP_APP_PASSWORD_HASH "$S_HASH"
    q SEARCH_INTERNAL_TOKEN "$S_SEARCH"
    q ANTHROPIC_API_KEY "$S_KEY"
    q ANTHROPIC_API_KEY_FALLBACK "$S_KEY2"
    q DATAFORSYNINGEN_TOKEN "$S_DK"
    q MML_API_KEY "$S_FI"
    q EARTHGREP_HOST_DATA "$EG/data"
    [ -z "$NAIP_INDEX" ] || q EARTHGREP_TOOLS_NAIP_INDEX_PATH "/data/imagery/naip-index/$NAIP_INDEX"
    if [ -n "$S_OSM" ]; then   # osm_find falls back to Overpass by itself while the database is unreachable
      q EARTHGREP_OSM_BACKEND postgis
      q EARTHGREP_OSM_DSN "postgresql://osm_reader:$S_OSM@$EG_DATA_HOST:5433/osm"
    fi
    # Non-secret settings from the repo at this commit: dev's (infra/aws/app/dev.env: the v2 agent flags) for both
    # stacks, then the app stack's own (infra/aws/app/app.env) on top. A later line wins, so app runs what dev runs
    # except where app.env says otherwise. Each key is written once, with its last value. Only KEY=value lines with
    # plain values; anything else stops the deploy before `up`.
    FLAG_FILES=("$DIR/repo/infra/aws/app/dev.env")
    [ "$STACK" = dev ] || FLAG_FILES+=("$DIR/repo/infra/aws/app/$STACK.env")
    declare -A FLAG=()
    FLAG_KEYS=()
    for FLAGS in "${FLAG_FILES[@]}"; do
      [ -f "$FLAGS" ] || continue
      while IFS= read -r line; do
        case $line in '' | '#'*) continue ;; esac
        [[ $line =~ ^([A-Z][A-Z0-9_]*)=([A-Za-z0-9._:/@,+-]*)$ ]] || { log "ERROR: bad line in $FLAGS: $line"; exit 1; }
        [ -n "${FLAG[${BASH_REMATCH[1]}]+set}" ] || FLAG_KEYS+=("${BASH_REMATCH[1]}")
        FLAG[${BASH_REMATCH[1]}]=${BASH_REMATCH[2]}
      done <"$FLAGS"
    done
    for k in "${FLAG_KEYS[@]}"; do q "$k" "${FLAG[$k]}"; done
  fi
} >"$TMP"
mv "$TMP" "$DIR/.env"
ln -sfn "$DIR/.env" "$DIR/repo/.env"

# --- this stack's Postgres role + database on the data box (idempotent) ----------------------------------------
if [ "$PROFILE" = app ]; then
  "$EG/bin/ensure-data-user.sh" "$STACK"
fi

# --- build and start ----------------------------------------------------------------------------------------------
cd "$DIR/repo"
export EG_GIT_SHA=${SHA:0:7}   # baked into the images: /api/v1/health "version"
RUNTIME=${EG_RUNTIME:-$(cat "$DIR/RUNTIME" 2>/dev/null || echo compose)}
if [ "$RUNTIME" = k8s ] && [ "$PROFILE" = app ]; then
  for _ in $(seq 36); do k3s ctr version >/dev/null 2>&1 && break; sleep 5; done   # at boot k3s may still start
  log "build $(git log -1 --format='%h %s') for k8s"
  docker compose build --quiet api agents
  # Same images as compose builds, tagged by commit and imported into k3s's containerd (no registry; every VM builds)
  for svc in api agents; do docker tag "eg-$STACK-$svc" "earthgrep-$svc:$EG_GIT_SHA"; done
  docker save "earthgrep-api:$EG_GIT_SHA" "earthgrep-agents:$EG_GIT_SHA" | k3s ctr -n k8s.io images import - >/dev/null
  log "images earthgrep-{api,agents}:$EG_GIT_SHA imported into k3s"
  if [ -s /etc/rancher/k3s/k3s.yaml ]; then   # only the server has the admin kubeconfig: it applies, for all nodes
    "$EG/bin/k8s-apply.sh" "$STACK" "$SHA" "${EG_K8S_PORT:-$PORT}"
  fi
  echo "${SHA}" >"$DIR/DEPLOYED.tmp" && mv "$DIR/DEPLOYED.tmp" "$DIR/DEPLOYED"
  exit 0
fi
if [ "$PROFILE" = app ]; then
  log "build $(git log -1 --format='%h %s')"
  docker compose build --quiet
  docker compose --profile placeholder rm -sf placeholder   # frees the port; --remove-orphans skips profiled services
  docker compose up -d --wait --remove-orphans api agents
else
  docker compose --profile app rm -sf api agents
  docker compose up -d --wait --remove-orphans placeholder
fi
echo "${SHA}" >"$DIR/DEPLOYED.tmp" && mv "$DIR/DEPLOYED.tmp" "$DIR/DEPLOYED"
[ -n "$SHA" ] || rm -f "$DIR/DEPLOYED"
curl -fsS --max-time 5 "http://127.0.0.1:$PORT/health" >/dev/null && log "up: $PROFILE ${SHA:0:7} on 127.0.0.1:$PORT"
docker compose ps --format 'table {{.Service}}\t{{.Status}}'
