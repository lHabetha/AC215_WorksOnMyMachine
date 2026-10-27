#!/usr/bin/env bash
# Create the test bucket, instance role, security group (no inbound) and one self-terminating i7ie.xlarge.
# Idempotent: existing pieces are reused. Costs money only from run-instances on (~$0.52/h, MAX_HOURS cap).
source "$(dirname "$0")/common.sh"

if [[ -n "$(instance_id)" ]]; then
  echo "instance already exists: $(instance_id)"; exit 1
fi

# 1. Bucket (private, encrypted by default, objects expire after 60 days).
if ! aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  aws s3api create-bucket --bucket "$BUCKET" --create-bucket-configuration LocationConstraint="$AWS_REGION" >/dev/null
  aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" --lifecycle-configuration \
    '{"Rules":[{"ID":"expire","Status":"Enabled","Filter":{},"Expiration":{"Days":60}}]}'
  aws s3api put-bucket-tagging --bucket "$BUCKET" --tagging 'TagSet=[{Key=Project,Value=earthgrep}]'
fi

# 2. Instance role: SSM shell + read/write on this bucket only.
if ! aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE" --tags $TAGS --assume-role-policy-document \
    '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
  aws iam put-role-policy --role-name "$ROLE" --policy-name bucket --policy-document "{
    \"Version\":\"2012-10-17\",\"Statement\":[
      {\"Effect\":\"Allow\",\"Action\":[\"s3:ListBucket\"],\"Resource\":\"arn:aws:s3:::$BUCKET\"},
      {\"Effect\":\"Allow\",\"Action\":[\"s3:GetObject\",\"s3:PutObject\",\"s3:DeleteObject\"],\"Resource\":\"arn:aws:s3:::$BUCKET/*\"}]}"
  aws iam create-instance-profile --instance-profile-name "$PROFILE_NAME" >/dev/null
  aws iam add-role-to-instance-profile --instance-profile-name "$PROFILE_NAME" --role-name "$ROLE"
  sleep 15  # IAM propagation before run-instances can use the profile
fi

# 3. Security group in the default VPC: no inbound rules at all (SSM needs outbound only).
VPC="$(aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text)"
SG="$(aws ec2 describe-security-groups --filters Name=group-name,Values=$SG_NAME Name=vpc-id,Values=$VPC \
  --query 'SecurityGroups[0].GroupId' --output text)"
if [[ "$SG" == "None" ]]; then
  SG="$(aws ec2 create-security-group --group-name "$SG_NAME" --vpc-id "$VPC" \
    --description "earthgrep test: no inbound" --query GroupId --output text)"
fi

# 4. Code: the working tree's tracked files plus this experiment folder (untracked until its PR).
RUN="$(date -u +%Y%m%dT%H%M%SZ)"
(cd "$REPO" && git rev-parse HEAD | tr -d "\n" && git diff --quiet || echo -n "-dirty") > "$EXP/GIT_SHA"
TMP="$(mktemp -d)"
(cd "$REPO" && git ls-files -z --cached --others --exclude-standard src pyproject.toml uv.lock experiments/aws-320m \
  | grep -zv ' [0-9]\.' | tar --null -T - -czf "$TMP/code.tgz")
aws s3 cp --only-show-errors "$TMP/code.tgz" "s3://$BUCKET/aws-320m/$RUN/code.tgz"
rm -rf "$TMP"

# 5. Instance: Ubuntu 24.04 amd64, 50 GB gp3 root, shutdown = terminate, user data starts vm/bootstrap.sh.
AMI="$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
  --query Parameter.Value --output text)"
USERDATA="$(sed -e "s|@BUCKET@|$BUCKET|g" -e "s|@RUN@|$RUN|g" -e "s|@MAX_HOURS@|$MAX_HOURS|g" -e "s|@CHAIN@|${CHAIN:-run}|g" -e "s|@YEARS@|${YEARS:-}|g" -e "s|@WBNAME@|${WBNAME:-worldbuild}|g" "$EXP/vm/bootstrap.sh")"
ID="$(aws ec2 run-instances --image-id "$AMI" --instance-type "$INSTANCE_TYPE" \
  --iam-instance-profile Name="$PROFILE_NAME" --security-group-ids "$SG" \
  --instance-initiated-shutdown-behavior terminate \
  ${SPOT:+--instance-market-options '{"MarketType":"spot","SpotOptions":{"SpotInstanceType":"one-time","InstanceInterruptionBehavior":"terminate"}}'} \
  --metadata-options HttpTokens=required,HttpEndpoint=enabled \
  --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":50,"VolumeType":"gp3","DeleteOnTermination":true}}]' \
  --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$NAME},{Key=Project,Value=earthgrep},{Key=Run,Value=$RUN}]" \
    "ResourceType=volume,Tags=[{Key=Project,Value=earthgrep}]" \
  --user-data "$USERDATA" --query 'Instances[0].InstanceId' --output text)"
echo "run $RUN  instance $ID  ($INSTANCE_TYPE, terminates itself after $MAX_HOURS h)"
echo "results: s3://$BUCKET/aws-320m/$RUN/"
