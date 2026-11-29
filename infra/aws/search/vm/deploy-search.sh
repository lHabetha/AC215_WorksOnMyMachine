#!/usr/bin/env bash
# Runs ON the search box, as root (sent by infra/aws/search/deploy.sh over SSM, or at boot with --boot).
#   deploy-search.sh <sha>     check out <sha> in /opt/earthgrep/search/repo, build the search image, up
#   deploy-search.sh --boot    the same for the commit deployed last (refreshes the token)
# Settings from /opt/earthgrep/.env (boot/search.sh); the token is re-read from Secrets Manager on every deploy.
# Git access: the read-only deploy key earthgrep/shared/GITHUB_DEPLOY_KEY_B64 (shared with the App VMs).
set -euo pipefail
REF=${1:?usage: deploy-search.sh <sha>|--boot}
EG=/opt/earthgrep
DIR=$EG/search
REPO_URL=git@github.com:lHabetha/AC215_WorksOnMyMachine.git
# GitHub's published ed25519 host key (docs.github.com, "GitHub's SSH key fingerprints").
GITHUB_HOST_KEY='github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl'
log() { echo "$(date -u +%FT%TZ) [deploy-search] $*"; }
# shellcheck source=/dev/null
source <(grep -E '^(SEARCH_IP|EARTHGREP_STORE|EARTHGREP_CURRENT_YEAR)=' "$EG/.env")
AWS_REGION=$(curl -fsS -X PUT -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' http://169.254.169.254/latest/api/token |
  xargs -I{} curl -fsS -H 'X-aws-ec2-metadata-token: {}' http://169.254.169.254/latest/meta-data/placement/region)
secret() { aws secretsmanager get-secret-value --region "$AWS_REGION" --secret-id "$1" --query SecretString --output text; }

umask 077
mkdir -p /root/.ssh
secret earthgrep/shared/GITHUB_DEPLOY_KEY_B64 | base64 -d >/root/.ssh/github_deploy
echo "$GITHUB_HOST_KEY" >/root/.ssh/known_hosts_github
export GIT_SSH_COMMAND="ssh -i /root/.ssh/github_deploy -o IdentitiesOnly=yes -o UserKnownHostsFile=/root/.ssh/known_hosts_github -o StrictHostKeyChecking=yes"
umask 022

mkdir -p "$DIR"
[ -d "$DIR/repo/.git" ] || git clone -q "$REPO_URL" "$DIR/repo"
git -C "$DIR/repo" fetch -q --tags --force origin
[ "$REF" != --boot ] || REF=$(cat "$DIR/DEPLOYED")
SHA=$(git -C "$DIR/repo" rev-parse --verify "$REF^{commit}")
git -C "$DIR/repo" checkout -q --detach "$SHA"

TOKEN=$(secret earthgrep/shared/SEARCH_INTERNAL_TOKEN)
case $TOKEN in *"'"* | *$'\n'*) log "ERROR: token contains a quote or newline"; exit 1 ;; esac
TMP=$(mktemp "$DIR/.env.XXXXXX")
chmod 600 "$TMP"
cat >"$TMP" <<ENV
COMPOSE_PROJECT_NAME='eg-search'
COMPOSE_FILE='docker-compose.yml:infra/compose/aws-search.yml'
COMPOSE_PROFILES='search'
SEARCH_IP='$SEARCH_IP'
SEARCH_INTERNAL_TOKEN='$TOKEN'
EARTHGREP_STORE='$EARTHGREP_STORE'
EARTHGREP_LAYER='l40-${EARTHGREP_CURRENT_YEAR}'
AWS_REGION='$AWS_REGION'
ENV
# S3 sources of the index and the change store (hot/cold tiers, docs/hot-cold-tiers.md)
grep -E '^EARTHGREP_[A-Z0-9_]+=' "$DIR/repo/infra/aws/search/sources.env" >>"$TMP" || true
mv "$TMP" "$DIR/repo/.env"   # compose reads .env from the project directory

mkdir -p /mnt/index/.remote /mnt/index/.scopes /mnt/index/massgis/index
# the search image runs as uid 10001 and writes the S3 mirror (.remote), polygon masks + extents (.scopes) and the
# MassGIS tile index (massgis/index; massgis/raw is written by root, infra/aws/massgis/to-nvme.sh) here
chown 10001 /mnt/index/.remote /mnt/index/.scopes /mnt/index/massgis/index
cd "$DIR/repo"
# The boot-time sync scripts from this checkout (hot/cold tiers: they skip the cold countries' files,
# docs/hot-cold-tiers.md)
install -m 755 infra/aws/search/vm/index-sync.sh "$EG/index-sync.sh"
if [ -f /etc/systemd/system/history-sync.service ]; then bash infra/aws/search/vm/history-sync.sh --no-start; fi
docker compose build -q search
docker compose up -d --remove-orphans
# The gate's nginx config is a bind-mounted template, rendered only when the container starts; compose does not see a
# change in it. Recreate the gate (about 1 s without it) when the template differs from the one it started with.
GATE_SUM=$(sha256sum infra/compose/search-gate.conf.template | cut -d' ' -f1)
if [ "$GATE_SUM" != "$(cat "$DIR/GATE_TEMPLATE_SHA256" 2>/dev/null)" ]; then
  docker compose up -d --force-recreate --no-deps search-gate
  echo "$GATE_SUM" >"$DIR/GATE_TEMPLATE_SHA256"
  log "search gate recreated (template changed)"
fi
echo "$SHA" >"$DIR/DEPLOYED"
log "search at $(git log -1 --format='%h %s')"
