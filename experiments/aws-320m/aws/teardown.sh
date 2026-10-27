#!/usr/bin/env bash
# Terminate the test instance (results stay in S3). With --all also delete the role, profile and security group;
# the bucket is kept unless --bucket is given too (its objects expire after 60 days anyway).
source "$(dirname "$0")/common.sh"
ID="$(instance_id)"
if [[ -n "$ID" ]]; then
  aws ec2 terminate-instances --instance-ids $ID --query 'TerminatingInstances[].CurrentState.Name' --output text
  aws ec2 wait instance-terminated --instance-ids $ID
fi
if [[ "${1:-}" == "--all" ]]; then
  aws iam remove-role-from-instance-profile --instance-profile-name "$PROFILE_NAME" --role-name "$ROLE" || true
  aws iam delete-instance-profile --instance-profile-name "$PROFILE_NAME" || true
  aws iam detach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore || true
  aws iam delete-role-policy --role-name "$ROLE" --policy-name bucket || true
  aws iam delete-role --role-name "$ROLE" || true
  SG="$(aws ec2 describe-security-groups --filters Name=group-name,Values=$SG_NAME --query 'SecurityGroups[0].GroupId' --output text)"
  [[ "$SG" != "None" ]] && aws ec2 delete-security-group --group-id "$SG"
  if [[ "${2:-}" == "--bucket" ]]; then aws s3 rb "s3://$BUCKET" --force; fi
fi
echo done
