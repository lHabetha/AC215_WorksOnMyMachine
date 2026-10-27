# Shared settings for infra/aws scripts (sourced). Refuses every account but the Earthgrep Management Account.
set -euo pipefail

export AWS_PROFILE="${AWS_PROFILE:-earthgrep-mgmt}"
export AWS_REGION="${AWS_REGION:-us-west-2}"
export AWS_PAGER=""
# IPv6 to AWS is black-holed on Linus's Mac network: without a short connect timeout the CLI waits minutes per call.
aws() { command aws --cli-connect-timeout 2 "$@"; }
EARTHGREP_AWS_ACCOUNT=094028239533  # linus@earthgrep.com, holds the credits

ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
# Never Linus's personal account (IAM user cs2680-cli, 5085...).
if [[ "$ACCOUNT" != "$EARTHGREP_AWS_ACCOUNT" ]]; then
  echo "refusing: profile $AWS_PROFILE is account $ACCOUNT, expected $EARTHGREP_AWS_ACCOUNT" >&2
  exit 1
fi

STATE_BUCKET="earthgrep-pulumi-$ACCOUNT-usw2"
KMS_ALIAS="alias/earthgrep-pulumi"
export PULUMI_BACKEND_URL="s3://$STATE_BUCKET"
