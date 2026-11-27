#!/usr/bin/env bash
# Recluster step 15: the quality gate of step 10's builds (gate.py), on the data box (runner.sh, go/15-gate):
#   15-gate.sh [--year 2025] [--version v1] [--cells-tol F --max-outside-frac F --tag NAME]
# Waits for step 10's DONE, then per layer (l40, l320) compares the new build with the live one under index/ and
# writes gate-<layer>.json / .md and GATE_PASSED or GATE_FAILED next to the build. The switch (later, with Linus)
# only uses a build whose gate passed. With --tag the reports are gate-<layer>-<tag>.json / .md, so a re-gate with
# tolerances (gate.py) keeps the first, exact gate's reports next to it.
set -euo pipefail
export AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
STEP=${STEP:-15-gate}
SRC=${RC_SRC:-$(cd "$(dirname "$0")/../../.." && pwd)}
COMMIT=${RC_COMMIT:-unknown}
YEAR=2025 VER=v1 TAG="" GATE_ARGS=()
while [ $# -gt 0 ]; do
  case $1 in
    --year) YEAR=$2; shift ;;
    --version) VER=$2; shift ;;
    --cells-tol | --max-outside-frac) GATE_ARGS+=("$1" "$2"); shift ;;
    --tag) TAG=-$2; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done
# shellcheck source=lib.sh
source "$SRC/infra/aws/recluster/lib.sh"
PREFIX=$RC/$YEAR-$VER
wait_for "$PREFIX/DONE" 30
W=$(mktemp -d)
ok=1
for lv in 40 320; do
  bid=$(aws s3 cp --quiet "$PREFIX/done/l$lv-$YEAR" - | awk '{print $1}')
  live=$(aws s3 ls "s3://$BUCKET/index/l$lv-$YEAR/" | awk '/PRE /{print $2}' | tr -d / | sort | tail -1)
  log "l$lv: new $bid, live $live"
  aws s3 cp --quiet "$PREFIX/index/l$lv-$YEAR/$bid/manifest.json" "$W/new-$lv.json"
  aws s3 cp --quiet "$PREFIX/out/verify-l$lv.json" "$W/verify-$lv.json" || echo '{}' >"$W/verify-$lv.json"
  aws s3 cp --quiet "s3://$BUCKET/index/l$lv-$YEAR/$live/manifest.json" "$W/live-$lv.json"
  if python3 "$SRC/infra/aws/recluster/gate.py" "$W/new-$lv.json" "$W/verify-$lv.json" "$W/live-$lv.json" "$W/l$lv" ${GATE_ARGS[@]+"${GATE_ARGS[@]}"}; then
    log "l$lv gate passed"
  else
    log "l$lv gate FAILED"
    ok=0
  fi
  aws s3 cp --quiet "$W/l$lv/gate.json" "$PREFIX/gate-l$lv$TAG.json"
  aws s3 cp --quiet "$W/l$lv/gate.md" "$PREFIX/gate-l$lv$TAG.md"
  cat "$W/l$lv/gate.md"
done
if [ $ok = 1 ]; then
  echo "$COMMIT $(date -u +%FT%TZ)" | aws s3 cp --quiet - "$PREFIX/GATE_PASSED"
else
  echo "$COMMIT $(date -u +%FT%TZ)" | aws s3 cp --quiet - "$PREFIX/GATE_FAILED"
  exit 1
fi
