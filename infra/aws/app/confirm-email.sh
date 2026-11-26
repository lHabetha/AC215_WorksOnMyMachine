#!/usr/bin/env bash
# Mark one account's email as confirmed (from a laptop), for test accounts that can't get the verify mail
# (*-probe@earthgrep.local) when nobody can click "Mark confirmed" on /app/users:
#   infra/aws/app/confirm-email.sh dev apikey-probe@earthgrep.local
# Sets users.email_verified_at = now() (migration 0014) in earthgrep_<stack> on the data box, if it is not set yet.
# Runs on ONE App VM through SSM (psql in a throwaway postgres:16 container, as copy-users.sh does), as the Postgres
# admin. Within 30 s the API sees it (user cache). Needs `aws login --profile earthgrep-mgmt`. Prints no secret.
set -euo pipefail
STACK=${1:?usage: confirm-email.sh dev|app EMAIL}
EMAIL=$(printf %s "${2:?usage: confirm-email.sh dev|app EMAIL}" | tr '[:upper:]' '[:lower:]')
case $STACK in app | dev) ;; *) echo "stack must be dev or app" >&2; exit 2 ;; esac
# Only plain addresses: the email goes into SQL text below, so nothing that could end the string.
[[ $EMAIL =~ ^[a-z0-9._+-]+@[a-z0-9.-]+$ ]] || { echo "not a plain email address: $EMAIL" >&2; exit 2; }
export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
aws() { command aws --cli-connect-timeout 2 "$@"; }   # IPv6 to AWS is black-holed on Linus's Mac network
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
[ "$ACCOUNT" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $ACCOUNT" >&2; exit 1; }

id=$(aws ec2 describe-instances --filters Name=tag:Role,Values=earthgrep-app-vm Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
[ -n "$id" ] && [ "$id" != None ] || { echo "no running App VM (tag Role=earthgrep-app-vm)" >&2; exit 1; }

# POSIX sh: SSM's AWS-RunShellScript may run this with dash.
read -r -d '' REMOTE <<VM || true
set -eu
. /opt/earthgrep/vm.env
PGPASSWORD=\$(aws secretsmanager get-secret-value --region "\$AWS_REGION" --secret-id earthgrep/shared/POSTGRES_ADMIN_PASSWORD --query SecretString --output text)
export PGPASSWORD
docker run --rm --network host -e PGPASSWORD postgres:16 psql -qX -v ON_ERROR_STOP=1 -h "\$EG_DATA_HOST" -U postgres \
  -d earthgrep_$STACK -c "UPDATE users SET email_verified_at = now() WHERE email = '$EMAIL' AND email_verified_at IS NULL" \
  -c "SELECT email, email_verified_at IS NOT NULL AS confirmed FROM users WHERE email = '$EMAIL'"
VM

cmd=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids "$id" --comment "confirm email ($STACK)" \
  --parameters "$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]]}))' "$REMOTE")" \
  --query Command.CommandId --output text)
status=0
aws ssm wait command-executed --command-id "$cmd" --instance-id "$id" 2>/dev/null || status=1
aws ssm get-command-invocation --command-id "$cmd" --instance-id "$id" \
  --query '[Status, StandardOutputContent, StandardErrorContent]' --output text
exit $status
