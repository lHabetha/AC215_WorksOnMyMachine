#!/usr/bin/env bash
# Once, from the Mac, after `aws login --profile earthgrep-mgmt`, from a checkout of the latest main:
#   bash infra/aws/ops/setup-team-dev.sh
# Gets dev.earthgrep.com ready for Linus and Nic to build the Massachusetts agent by merging to main (28 Nov 2026):
# 1. Targeted `pulumi up` (infra/aws/team.py), 1 to create, nothing else:
#      eg-admin-nic-guard   Deny on Nic's admin role: no S3 deletes in the earthgrep-* buckets, no lifecycle expiry,
#                           no terminating Pulumi-managed boxes, no removing the guard. Answer "yes" only if the
#                           preview says "1 to create".
# 2. Restarts the ops runner on the data box with the new ops-runner.sh: dev now follows main (auto-dev), and later
#    changes to ops-runner.sh load by themselves. It waits until no ops step is running, so no deploy is cut off.
#    Right after the restart the runner deploys the newest main to dev once (about 10 minutes).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
git fetch -q origin main
if [ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]; then
  echo "this checkout is not the latest main: run  git checkout main && git pull  first" >&2
  exit 1
fi
source infra/aws/common.sh
U=urn:pulumi:prod::earthgrep
(
  cd infra/aws
  pulumi login "$PULUMI_BACKEND_URL"
  pulumi stack select prod
  pulumi up --target "$U::aws:iam/rolePolicy:RolePolicy::eg-admin-nic-guard"
)

OPS=earthgrep-ops-$ACCOUNT-usw2
busy() {   # exit 0 while an ops step is running: a running step rewrites its status file every 30 s
  aws s3api list-objects-v2 --bucket "$OPS" --prefix status/ops/ --query 'Contents[].LastModified' --output json |
    python3 -c '
import datetime, json, sys
now = datetime.datetime.now(datetime.timezone.utc)
times = [datetime.datetime.fromisoformat(t.replace("Z", "+00:00")) for t in (json.load(sys.stdin) or [])]
sys.exit(0 if any((now - t).total_seconds() < 90 for t in times) else 1)'
}
for i in $(seq 120); do
  busy || break
  [ "$i" = 1 ] && echo "an ops step is running: waiting until it ends (checks every 15 s, at most 30 min)"
  [ "$i" = 120 ] && { echo "still busy after 30 min: run this script again later (step 1 is done)" >&2; exit 1; }
  sleep 15
done
bash infra/aws/ops/run.sh stop ops-runner | tail -2
bash infra/aws/ops/run.sh infra/aws/ops/ops-runner.sh 30
sleep 20
bash infra/aws/ops/run.sh status ops-runner | tail -6
echo
echo "Done. Dev now follows main. Progress: https://dev.earthgrep.com/api/v1/ops/status (steps auto-dev-...)"
