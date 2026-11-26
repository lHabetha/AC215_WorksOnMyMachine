#!/usr/bin/env bash
# From the Mac, after `aws login --profile earthgrep-mgmt`, from a checkout of the latest main:
#   bash infra/aws/massgis/start.sh
# 1. Pulumi, targeted at three role policies only (infra/aws/iam.py): 3 to update (eg-data, eg-search, eg-app: read
#    and write massgis/), nothing else. Answer "yes" when the preview says so.
# 2. copy-raw.sh as a job on the data box: MassGIS bucket -> s3://<data>/massgis/raw/ (server-side, ~1 h, rough).
# 3. to-nvme.sh as a job on the search box: waits for the S3 copy, then copies onto /mnt/index/massgis/ while there
#    is room (see to-nvme.sh). After step 3 the Mac may sleep or go offline: both jobs run on AWS.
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
    --target "$U::aws:iam/rolePolicy:RolePolicy::eg-data" \
    --target "$U::aws:iam/rolePolicy:RolePolicy::eg-search" \
    --target "$U::aws:iam/rolePolicy:RolePolicy::eg-app"
)
echo "waiting 20 s for the role changes to reach EC2 (IAM is eventually consistent)"
sleep 20
infra/aws/ops/run.sh infra/aws/massgis/copy-raw.sh
EG_BOX=eg-search infra/aws/ops/run.sh infra/aws/massgis/to-nvme.sh
echo
echo "Started. Progress:"
echo "  infra/aws/ops/run.sh status copy-raw"
echo "  EG_BOX=eg-search infra/aws/ops/run.sh status to-nvme"
