#!/usr/bin/env bash
# Runs ON an agent lab VM, as root (`sudo eg-deploy ...` in a shell there, or infra/aws/lab/deploy.sh from a laptop).
# Deploys the lab stack (docker-compose.yml + infra/compose/aws-lab.yml) at <name>.earthgrep.com:
#   deploy-lab.sh <ref>     a branch (origin/<ref>), tag or commit: check out, build, up. Push the branch first.
#   deploy-lab.sh --boot    redeploy what ran before (newest main the first time); the boot script calls this
#   deploy-lab.sh status    what runs, and /health
# The lab scripts themselves always come from the newest main (/opt/earthgrep/tools), never from the deployed branch.
# Settings: /opt/earthgrep/vm.env (from Pulumi). Secrets: Secrets Manager earthgrep/lab-<name>/* and the few shared
# ones in infra/aws/lab.py SHARED, written to /opt/earthgrep/lab/.env (0600), never printed.
set -euo pipefail
REF=${1:?usage: deploy-lab.sh <branch|tag|sha> | --boot | status}
EG=${EG_ROOT:-/opt/earthgrep}
DIR=$EG/lab
PORT=9000
log() { echo "$(TZ=America/New_York date '+%F %T %Z') [deploy-lab] $*"; }
# shellcheck source=/dev/null
source "$EG/vm.env"   # AWS_REGION EG_LAB EG_DATA_HOST EG_SEARCH_HOST EARTHGREP_STORE

if [ "$REF" = status ]; then
  echo "lab $EG_LAB: $(cat "$DIR/DEPLOYED" 2>/dev/null || echo nothing) $(cat "$DIR/DEPLOYED_REF" 2>/dev/null || true)"
  curl -fsS --max-time 3 "http://127.0.0.1:$PORT/health" || echo DOWN
  echo
  cd "$DIR/repo" && docker compose ps --format 'table {{.Service}}\t{{.Status}}'
  exit 0
fi

# --- the lab scripts from the newest main, then re-run this script from there (once) ------------------------------
if [ -z "${EG_SELF_UPDATED:-}" ] && [ -d "$EG/tools/.git" ]; then
  git -C "$EG/tools" fetch -q origin main && git -C "$EG/tools" checkout -q --detach origin/main
  for f in "$EG"/tools/infra/aws/lab/vm/*.sh; do
    [ -f "$f" ] || continue
    install -m 755 "$f" "$EG/bin/.$(basename "$f").new" && mv "$EG/bin/.$(basename "$f").new" "$EG/bin/$(basename "$f")"
  done
  EG_SELF_UPDATED=1 exec "$EG/bin/deploy-lab.sh" "$@"
fi

secret() {   # secret <name> [default]: the SecretString, or the default if the secret has no value yet
  aws secretsmanager get-secret-value --region "$AWS_REGION" --secret-id "$1" --query SecretString --output text \
    2>/dev/null || { [ $# -ge 2 ] && echo "$2"; } || { log "ERROR: secret $1 not readable"; return 1; }
}

# --- which commit -------------------------------------------------------------------------------------------------
mkdir -p "$DIR"
[ -d "$DIR/repo/.git" ] || git clone -q "${EG_REPO_URL:-git@github.com:lHabetha/AC215_WorksOnMyMachine.git}" "$DIR/repo"
git -C "$DIR/repo" fetch -q --prune --tags --force origin
BOOT=""
if [ "$REF" = --boot ]; then
  BOOT=1 REF=$(cat "$DIR/DEPLOYED" 2>/dev/null || echo main)
fi
SHA=$(git -C "$DIR/repo" rev-parse -q --verify "origin/$REF^{commit}" || git -C "$DIR/repo" rev-parse -q --verify "$REF^{commit}") \
  || { log "ERROR: $REF is no branch on GitHub, tag or commit (pushed?)"; exit 2; }
git -C "$DIR/repo" checkout -q --detach "$SHA"
# Imagery, checker and agent fixes land on main: say so when the deployed commit does not contain the newest main.
if ! git -C "$DIR/repo" merge-base --is-ancestor origin/main "$SHA"; then
  behind=$(git -C "$DIR/repo" rev-list --count "$SHA..origin/main")
  log "NOTE: $REF lacks $behind commit(s) of main (imagery/agent fixes): merge main into your branch to test against them"
fi

# --- .env (rewritten on every deploy, so a rotated secret takes effect) ------------------------------------------
L=earthgrep/lab-$EG_LAB
S_PG=$(secret "$L/POSTGRES_PASSWORD")
S_REDIS=$(secret "$L/REDIS_PASSWORD")
S_SESSION=$(secret "$L/EARTHGREP_SESSION_SECRET")
S_HASH=$(secret "$L/EARTHGREP_APP_PASSWORD_HASH" "")   # empty: nobody can make the first admin
# The owner's own Anthropic key, set on the VM with `sudo eg-set-key` (never in AWS): his spending, his limits.
S_KEY=$(cat "$DIR/anthropic.key" 2>/dev/null || true)
[ -n "$S_KEY" ] || log "WARNING: no Anthropic key yet: the agent fails every message until you run  sudo eg-set-key"
S_SEARCH=$(secret earthgrep/shared/SEARCH_INTERNAL_TOKEN)
S_DK=$(secret earthgrep/shared/DATAFORSYNINGEN_TOKEN "")
S_FI=$(secret earthgrep/shared/MML_API_KEY "")
S_OSM=$(secret earthgrep/shared/OSM_READER_PASSWORD "")
# NAIP footprint index for the imagery checks, as on the App VMs (deploy-stack.sh).
mkdir -p "$EG/data/imagery/naip-index"
aws s3 sync --only-show-errors --region "$AWS_REGION" "$EARTHGREP_STORE/imagery/naip-index/" \
  "$EG/data/imagery/naip-index/" || log "WARNING: NAIP index not synced (imagery checks fail)"
NAIP_INDEX=$(ls "$EG/data/imagery/naip-index/" | grep '\.parquet$' | sort | tail -n 1 || true)

TMP=$(mktemp "$DIR/.env.XXXXXX")
chmod 600 "$TMP"
q() {   # single quotes: compose never interpolates the `$` in an argon2 hash
  case $2 in *"'"* | *$'\n'*) log "ERROR: $1 contains a quote or newline"; exit 1 ;; esac
  printf "%s='%s'\n" "$1" "$2"
}
{
  q COMPOSE_PROJECT_NAME eg-lab
  q COMPOSE_FILE docker-compose.yml:infra/compose/aws-lab.yml
  q COMPOSE_PROFILES app,data
  q EG_HTTP_PORT "$PORT"
  q EG_SEARCH_HOST "$EG_SEARCH_HOST"
  q EARTHGREP_STORE "$EARTHGREP_STORE"
  q EARTHGREP_LAYER "${EARTHGREP_LAYER:-l40-2025}"
  q POSTGRES_PASSWORD "$S_PG"
  q REDIS_PASSWORD "$S_REDIS"
  q EARTHGREP_SESSION_SECRET "$S_SESSION"
  q EARTHGREP_APP_PASSWORD_HASH "$S_HASH"
  q SEARCH_INTERNAL_TOKEN "$S_SEARCH"
  q ANTHROPIC_API_KEY "$S_KEY"
  q DATAFORSYNINGEN_TOKEN "$S_DK"
  q MML_API_KEY "$S_FI"
  q EARTHGREP_HOST_DATA "$EG/data"
  [ -z "$NAIP_INDEX" ] || q EARTHGREP_TOOLS_NAIP_INDEX_PATH "/data/imagery/naip-index/$NAIP_INDEX"
  if [ -n "$S_OSM" ]; then
    q EARTHGREP_OSM_BACKEND postgis
    q EARTHGREP_OSM_DSN "postgresql://osm_reader:$S_OSM@$EG_DATA_HOST:5433/osm"
  fi
  # Non-secret flags from the deployed commit: dev's (infra/aws/app/dev.env), then the lab's own (infra/aws/lab/lab.env)
  # on top. A later line wins, so a branch can try other flags by editing lab.env.
  for FLAGS in "$DIR/repo/infra/aws/app/dev.env" "$DIR/repo/infra/aws/lab/lab.env"; do
    [ -f "$FLAGS" ] || continue
    while IFS= read -r line; do
      case $line in '' | '#'*) continue ;; esac
      [[ $line =~ ^([A-Z][A-Z0-9_]*)=([A-Za-z0-9._:/@,+-]*)$ ]] || { log "ERROR: bad line in $FLAGS: $line"; exit 1; }
      q "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}"
    done <"$FLAGS"
  done
  q EARTHGREP_PUBLIC_URL "https://$EG_LAB.earthgrep.com"   # after dev.env, which sets dev's (mailed links)
} >"$TMP"
mv "$TMP" "$DIR/.env"
ln -sfn "$DIR/.env" "$DIR/repo/.env"

# --- build and start ----------------------------------------------------------------------------------------------
cd "$DIR/repo"
export EG_GIT_SHA=${SHA:0:7}   # baked into the images: /api/v1/health "version"
log "build $(git log -1 --format='%h %s')"
docker compose build --quiet
docker compose up -d --wait --remove-orphans redis postgres api agents
echo "$SHA" >"$DIR/DEPLOYED.tmp" && mv "$DIR/DEPLOYED.tmp" "$DIR/DEPLOYED"
[ -n "$BOOT" ] || echo "$REF" >"$DIR/DEPLOYED_REF"
docker image prune -f --filter until=72h >/dev/null || true   # many branches: keep the disk from filling up
curl -fsS --max-time 5 "http://127.0.0.1:$PORT/health" >/dev/null && log "up: $REF = ${SHA:0:7} at https://$EG_LAB.earthgrep.com"
docker compose ps --format 'table {{.Service}}\t{{.Status}}'
