#!/usr/bin/env bash
# Ops step `energy-load <YYYY-MM>` (infra/aws/ops/go): build energy_us.gpkg from the public EIA/USGS files, keep it at
# s3://<data>/osm/energy/<version>/ (the monthly rebuild loads it from there), and load it into the LIVE OSM database
# with energy-apply.sh. Runs ON the data box as root with its instance role: as the ops step (the runner's checkout) or
#   infra/aws/ops/run.sh infra/aws/osm/energy-load.sh 2026-12      (from a laptop; then it checks out origin/main)
# The tables are new (energy_*); nothing that exists is changed, and code that does not ask for them never reads them.
# The build runs in the uv image the app images use, so the box needs only docker. About 10 minutes.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
VERSION=${1:?usage: energy-load.sh <YYYY-MM>}
[[ $VERSION =~ ^20[0-9]{2}-(0[1-9]|1[0-2])$ ]] || { echo "version must be YYYY-MM, got $VERSION" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd)
if [ ! -f "$HERE/energy_fetch.sh" ]; then
  # Started alone (infra/aws/ops/run.sh sends only this file): use the rebuild's checkout of the repo at origin/main,
  # as energy-apply.sh does (same directory, same read-only deploy key).
  R=/opt/earthgrep/osm/repo
  if [ ! -f /root/.ssh/earthgrep_deploy ]; then
    install -d -m 700 /root/.ssh
    aws secretsmanager get-secret-value --secret-id earthgrep/shared/GITHUB_DEPLOY_KEY_B64 --query SecretString \
      --output text | base64 -d >/root/.ssh/earthgrep_deploy
    chmod 600 /root/.ssh/earthgrep_deploy
  fi
  grep -q earthgrep_deploy /root/.ssh/config 2>/dev/null ||
    printf 'Host github.com\n  IdentityFile /root/.ssh/earthgrep_deploy\n  IdentitiesOnly yes\n' >>/root/.ssh/config
  grep -q '^github.com ssh-ed25519' /root/.ssh/known_hosts 2>/dev/null ||
    echo 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl' >>/root/.ssh/known_hosts
  command -v git >/dev/null || dnf install -y -q git >/dev/null
  [ -d "$R/.git" ] || git clone -q git@github.com:lHabetha/AC215_WorksOnMyMachine.git "$R"
  git -C "$R" fetch -q --force origin '+refs/heads/*:refs/remotes/origin/*'
  git -C "$R" checkout -q --detach origin/main
  HERE=$R/infra/aws/osm
  echo "repo at origin/main = $(git -C "$R" log -1 --format='%h %s')"
fi
BUCKET=earthgrep-data-094028239533-usw2
OUT=/osm/work/energy-build-$VERSION
UV_IMAGE=ghcr.io/astral-sh/uv:0.12.24-python3.14-trixie-slim   # as src/*/Dockerfile
log() { echo "$(date -u +%FT%TZ) [energy-load] $*"; }

rm -rf "$OUT"
mkdir -p "$OUT/data"
cp "$HERE/energy_fetch.sh" "$HERE/energy_build.py" "$OUT/"
log "building energy_us.gpkg in $UV_IMAGE"
docker run --rm -v "$OUT:/w" -w /w "$UV_IMAGE" bash -c '
  set -e
  apt-get update -qq && apt-get install -y -qq curl unzip file >/dev/null
  bash energy_fetch.sh data
  uvx --quiet --with geopandas --with pyogrio --with openpyxl --with shapely --with pyproj \
    python -I energy_build.py data energy_us.gpkg'
log "built: $(du -h "$OUT/energy_us.gpkg" | cut -f1); $(head -c 300 "$OUT/energy_us.gpkg.summary.json" | tr -d '\n ')"
if aws s3 cp --only-show-errors "$OUT/energy_us.gpkg" "s3://$BUCKET/osm/energy/$VERSION/energy_us.gpkg"; then
  aws s3 cp --only-show-errors "$OUT/energy_us.gpkg.summary.json" "s3://$BUCKET/osm/energy/$VERSION/summary.json" || true
  log "kept at s3://$BUCKET/osm/energy/$VERSION/"
else
  log "upload to s3://$BUCKET/osm/energy/$VERSION/ failed: loading the local file; the monthly rebuild skips energy until it is there"
fi
ENERGY_GPKG=$OUT/energy_us.gpkg bash "$HERE/energy-apply.sh" --version "$VERSION"
rm -rf "$OUT/data"
log "done"
