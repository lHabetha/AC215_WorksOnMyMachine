# Shared settings for the aws-320m test (sourced by launch.sh, status.sh, teardown.sh). Never prints secrets.
set -euo pipefail

export AWS_PROFILE="${AWS_PROFILE:-earthgrep-mgmt}"
EARTHGREP_AWS_ACCOUNT="${EARTHGREP_AWS_ACCOUNT:-094028239533}"  # Earthgrep Management Account (holds the credits)
export AWS_REGION="${AWS_REGION:-us-west-2}"
export AWS_PAGER=""

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXP="$(cd "$HERE/.." && pwd)"
REPO="$(cd "$EXP/../.." && pwd)"

ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
# Only the Earthgrep account (linus@earthgrep.com). Never Linus's personal account (user cs2680-cli, 5085...).
if [[ -z "${EARTHGREP_AWS_ACCOUNT:-}" || "$ACCOUNT" != "$EARTHGREP_AWS_ACCOUNT" || "$ACCOUNT" == 508575763707 ]]; then
  echo "refusing: profile $AWS_PROFILE is account $ACCOUNT, expected EARTHGREP_AWS_ACCOUNT=${EARTHGREP_AWS_ACCOUNT:-unset}" >&2
  exit 1
fi
BUCKET="${BUCKET:-earthgrep-test-$ACCOUNT-usw2}"
ROLE="eg-test-role"
PROFILE_NAME="eg-test-profile"
SG_NAME="eg-test-sg"
NAME="${NAME:-eg-test-320m}"
INSTANCE_TYPE="${INSTANCE_TYPE:-i7ie.xlarge}"
MAX_HOURS="${MAX_HOURS:-10}"
TAGS="Key=Project,Value=earthgrep Key=Purpose,Value=aws-320m-test"

instance_id() {
  aws ec2 describe-instances \
    --filters "Name=tag:Name,Values=$NAME" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
    --query 'Reservations[].Instances[].InstanceId' --output text
}
