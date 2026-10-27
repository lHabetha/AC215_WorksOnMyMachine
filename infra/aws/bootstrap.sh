#!/usr/bin/env bash
# One-time (idempotent): the S3 bucket that holds Pulumi state and the KMS key that encrypts Pulumi secrets.
# Everything else is in Pulumi. Usage: infra/aws/bootstrap.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

if ! aws s3api head-bucket --bucket "$STATE_BUCKET" 2>/dev/null; then
  aws s3api create-bucket --bucket "$STATE_BUCKET" \
    --create-bucket-configuration "LocationConstraint=$AWS_REGION" >/dev/null
  echo "created s3://$STATE_BUCKET"
fi
aws s3api put-public-access-block --bucket "$STATE_BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --bucket "$STATE_BUCKET" --versioning-configuration Status=Enabled
aws s3api put-bucket-tagging --bucket "$STATE_BUCKET" --tagging 'TagSet=[{Key=Project,Value=earthgrep}]'

if ! aws kms describe-key --key-id "$KMS_ALIAS" >/dev/null 2>&1; then
  key=$(aws kms create-key --description "Earthgrep Pulumi secrets" --tags TagKey=Project,TagValue=earthgrep \
    --query KeyMetadata.KeyId --output text)
  aws kms create-alias --alias-name "$KMS_ALIAS" --target-key-id "$key"
  echo "created $KMS_ALIAS"
fi
echo "state: $PULUMI_BACKEND_URL  secrets: awskms://$KMS_ALIAS?region=$AWS_REGION"
