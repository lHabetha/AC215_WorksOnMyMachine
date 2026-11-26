#!/usr/bin/env bash
# Once, from the Mac, after `aws login --profile earthgrep-mgmt`, from a checkout of the latest main:
#   bash infra/aws/ops/start-ops-runner.sh
# 1. Targeted `pulumi up` (infra/aws/iam.py), 2 to create, nothing else:
#      eg-data-ops-runner  the data box may send SSM shell commands to the App VMs only, and write status/ops/ (ops bucket)
#      eg-app-ops-status   the App VMs may read status/ (ops bucket) and history/recluster/ (data bucket), read only
#    Answer "yes" only if the preview says "2 to create".
# 2. Starts the ops runner on the data box for 30 days (ops-runner.sh next to this file, unit eg-job-ops-runner).
#    From then on a merged file infra/aws/ops/go/<step> runs an allowlisted deploy command without the Mac.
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
  pulumi up \
    --target "$U::aws:iam/rolePolicy:RolePolicy::eg-data-ops-runner" \
    --target "$U::aws:iam/rolePolicy:RolePolicy::eg-app-ops-status"
)
echo "waiting 20 s for the new policies to reach EC2 (IAM is eventually consistent)"
sleep 20
bash infra/aws/ops/run.sh infra/aws/ops/ops-runner.sh 30
sleep 15
bash infra/aws/ops/run.sh status ops-runner | tail -5
echo
echo "Started. Threads now add infra/aws/ops/go/<step> files; progress: https://dev.earthgrep.com/api/v1/ops/status"
