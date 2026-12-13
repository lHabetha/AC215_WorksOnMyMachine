#!/usr/bin/env bash
# Local test of ops-runner.sh (no AWS, no GitHub): a throwaway git repo stands in for main, a fake `aws` on PATH
# takes the status uploads, and a fake infra/aws/app/deploy.sh records what would be deployed.
#   bash infra/aws/ops/test-ops-runner.sh      prints "ok: ..." per check, exits 1 on the first failure
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
fail() { echo "FAIL: $*" >&2; echo "--- runner log" >&2; cat "$T/runner.log" >&2 || true; exit 1; }
ok() { echo "ok: $*"; }

mkdir -p "$T/bin" "$T/jobs"
cat >"$T/bin/aws" <<'SH'
#!/usr/bin/env bash
cat >/dev/null 2>&1 || true   # status JSON on stdin
echo "aws $*" >>"$AWS_FAKE_LOG"
SH
chmod +x "$T/bin/aws"
export PATH="$T/bin:$PATH" AWS_FAKE_LOG=$T/aws.log
git config --global init.defaultBranch >/dev/null 2>&1 || true

git init -q --bare "$T/origin.git"
git clone -q "$T/origin.git" "$T/src" 2>/dev/null
cd "$T/src"
git config user.email test@example.invalid
git config user.name test
mkdir -p infra/aws/ops/go infra/aws/app src docs
cp "$HERE/ops-runner.sh" infra/aws/ops/ops-runner.sh
echo "# steps" >infra/aws/ops/go/README.md
cat >infra/aws/app/deploy.sh <<'SH'
#!/usr/bin/env bash
echo "deploy $*" >>"$DEPLOY_FAKE_LOG"
SH
echo a >src/a.txt
echo d >docs/d.md
commit() { git add -A && git commit -qm "$1" && git push -q origin HEAD:main 2>/dev/null; git rev-parse HEAD; }
A=$(commit A)
export DEPLOY_FAKE_LOG=$T/deploy.log
touch "$DEPLOY_FAKE_LOG"

# The runner runs as a copy in jobs/, like run.sh installs it on the box.
cp infra/aws/ops/ops-runner.sh "$T/jobs/ops-runner.sh"
run() {
  EG_REPO_URL=$T/origin.git EG_OPS_WORK=$T/work EG_OPS_BUCKET=s3://fake EG_OPS_AWS_CONFIG_KEEP=1 EG_OPS_ONCE=1 \
    EG_OPS_SELF_UPDATE=${SELF:-0} bash "$T/jobs/ops-runner.sh" 1 >>"$T/runner.log" 2>&1
}
deploys() { wc -l <"$DEPLOY_FAKE_LOG" | tr -d ' '; }

run
grep -qx "deploy dev $A" "$DEPLOY_FAKE_LOG" || fail "first start deploys main"
ok "first start deploys main ($(deploys) deploy)"

run
[ "$(deploys)" = 1 ] || fail "same main deploys again"
ok "unchanged main: no deploy"

echo d2 >docs/d.md
B=$(commit docs-only)
run
[ "$(deploys)" = 1 ] || fail "docs-only merge deployed"
[ "$(cat "$T/work/auto-dev-last")" = "$B" ] || fail "docs-only merge not recorded"
ok "docs-only merge: no deploy"

echo a2 >src/a.txt
C=$(commit src-change)
run
grep -qx "deploy dev $C" "$DEPLOY_FAKE_LOG" || fail "src change not deployed"
ok "src change: deploys dev $C"

echo "auto-dev off" >infra/aws/ops/go/20261128-01-off
echo a3 >src/a.txt
commit off-and-src >/dev/null
run
[ "$(deploys)" = 2 ] || fail "deployed while auto-dev is off"
ok "auto-dev off: no deploy"

echo "auto-dev on" >infra/aws/ops/go/20261128-02-on
E=$(commit on)
run
grep -qx "deploy dev $E" "$DEPLOY_FAKE_LOG" || fail "auto-dev on did not deploy the pending change"
ok "auto-dev on: deploys the change made while off"

echo "deploy dev" >infra/aws/ops/go/20261128-03-deploy
echo a4 >src/a.txt
F=$(commit go-deploy)
run
[ "$(deploys)" = 4 ] || fail "go-step deploy dev plus auto-dev deployed twice ($(deploys))"
ok "go-step deploy dev counts as the dev deploy (no double deploy)"

echo "release" >infra/aws/ops/go/20261128-04-release
commit refused >/dev/null
run
grep -q "refused 20261128-04-release" "$T/runner.log" || fail "release was not refused"
ok "release is refused"

# Self-update: a broken ops-runner.sh on main is ignored, a good one replaces the running copy.
echo 'if then' >>infra/aws/ops/ops-runner.sh
commit broken-runner >/dev/null
SELF=1 run
grep -q "has a syntax error: keeping the running copy" "$T/runner.log" || fail "broken runner not rejected"
cmp -s "$T/jobs/ops-runner.sh" "$HERE/ops-runner.sh" || fail "broken runner replaced the running copy"
ok "broken ops-runner.sh on main: running copy kept"

cp "$HERE/ops-runner.sh" infra/aws/ops/ops-runner.sh
echo '# new version' >>infra/aws/ops/ops-runner.sh
commit good-runner >/dev/null
SELF=1 run
grep -q "restarting with the new copy" "$T/runner.log" || fail "good runner did not restart"
tail -n 1 "$T/jobs/ops-runner.sh" | grep -qx '# new version' || fail "running copy not replaced"
ok "changed ops-runner.sh on main: runner replaces itself"
# The allowlist itself: chat-report takes only a stack, a mode and plain words or numbers.
eval "$(sed -n '/^allowed() {/,/^}/p' "$HERE/ops-runner.sh")"
for good in "chat-report dev timings netherlands lakes" "chat-report app new 7" "chat-report app new 7 2"; do
  # shellcheck disable=SC2086
  allowed $good || fail "allowlist refused: $good"
done
for bad in "chat-report prod new 7" "chat-report app timings" "chat-report app timings a'b" "chat-report app new x" \
  "chat-report app new 7 0" "chat-report app timings a b c d e" "chat-report app drop 7"; do
  # shellcheck disable=SC2086
  ! allowed $bad || fail "allowlist took: $bad"
done
ok "chat-report: allowlist checks stack, mode and words"
allowed energy-load 2026-12 || fail "allowlist refused: energy-load 2026-12"
for bad in "energy-load" "energy-load 2026-13" "energy-load 2026-12 x" "energy-load ../x" "energy-load 2026-12;id"; do
  # shellcheck disable=SC2086
  ! allowed $bad || fail "allowlist took: $bad"
done
ok "energy-load: allowlist takes one YYYY-MM version only"
echo "all ops-runner checks passed"
