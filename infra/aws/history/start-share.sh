#!/usr/bin/env bash
# Phase 1 from the Mac, after `aws login --profile earthgrep-mgmt`, from a checkout of the latest main:
#   bash infra/aws/history/start-share.sh
# 1. Pulumi, targeted at the build VM's resources only (infra/aws/history.py) and the search box's role policy
#    (read history/): 6 to create, 1 to update (eg-search), nothing else. Answer "yes" when the preview says so.
# 2. The storage test as a job on the data box (history-vm.sh share); the Mac may sleep afterwards.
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
    --target "$U::aws:ec2/securityGroup:SecurityGroup::eg-history-build" \
    --target "$U::aws:iam/role:Role::eg-history-build" \
    --target "$U::aws:iam/rolePolicyAttachment:RolePolicyAttachment::eg-history-build-ssm" \
    --target "$U::aws:iam/rolePolicy:RolePolicy::eg-history-build" \
    --target "$U::aws:iam/instanceProfile:InstanceProfile::eg-history-build" \
    --target "$U::aws:iam/rolePolicy:RolePolicy::eg-data-history" \
    --target "$U::aws:iam/rolePolicy:RolePolicy::eg-search"
)
echo "waiting 20 s for the new role to reach EC2 (IAM is eventually consistent)"
sleep 20
infra/aws/ops/run.sh infra/aws/history/history-vm.sh share
echo
echo "Started. Progress:  infra/aws/ops/run.sh status history-vm"
