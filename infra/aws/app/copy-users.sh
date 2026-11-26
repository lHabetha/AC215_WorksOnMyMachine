#!/usr/bin/env bash
# Copy the accounts of dev.earthgrep.com to app.earthgrep.com, once, at the first release (from a laptop).
#   infra/aws/app/copy-users.sh
# Copies the `users` rows (email, name, argon2id password hash, role, status, email verified) from database
# earthgrep_dev to earthgrep_app on the data box, so everyone logs in on app with their dev password and admins stay admins. Skips the
# latency test account and every email app already has (ON CONFLICT DO NOTHING), so running it again changes nothing.
# Chats, jobs and invites stay on dev. Login cookies do not carry over (each stack has its own session secret).
# Runs on ONE App VM through SSM (psql in a throwaway postgres:16 container, as infra/aws/app/vm/ensure-data-user.sh
# does), as the Postgres admin. The app stack must have started once (the API creates the tables on start).
# Needs `aws login --profile earthgrep-mgmt`. Prints counts per role, never a password or hash.
set -euo pipefail
export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
[ "$ACCOUNT" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $ACCOUNT" >&2; exit 1; }

id=$(aws ec2 describe-instances --filters Name=tag:Role,Values=earthgrep-app-vm Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
[ -n "$id" ] && [ "$id" != None ] || { echo "no running App VM (tag Role=earthgrep-app-vm)" >&2; exit 1; }

# POSIX sh: SSM's AWS-RunShellScript may run this with dash.
read -r -d '' REMOTE <<'VM' || true
set -eu
. /opt/earthgrep/vm.env
PGPASSWORD=$(aws secretsmanager get-secret-value --region "$AWS_REGION" --secret-id earthgrep/shared/POSTGRES_ADMIN_PASSWORD --query SecretString --output text)
export PGPASSWORD
docker run --rm -i --network host -e PGPASSWORD postgres:16 sh -s "$EG_DATA_HOST" <<'SH'
set -eu
H=$1
C=id,email,name,password_hash,role,status,session_version,created_at,last_login_at,email_verified_at
psql -qX -v ON_ERROR_STOP=1 -h "$H" -U postgres -d earthgrep_dev \
  -c "\copy (SELECT $C FROM users WHERE email <> 'latency-probe@earthgrep.local') TO '/tmp/users.tsv'"
echo "dev accounts to copy: $(wc -l </tmp/users.tsv)"
psql -qX -v ON_ERROR_STOP=1 -h "$H" -U postgres -d earthgrep_app <<SQL
CREATE TEMP TABLE u AS SELECT $C FROM users LIMIT 0;
\copy u ($C) FROM '/tmp/users.tsv'
INSERT INTO users ($C) SELECT $C FROM u ON CONFLICT DO NOTHING;
\echo app accounts now, per role:
SELECT role, status, count(*) FROM users GROUP BY role, status ORDER BY role, status;
SQL
SH
VM

cmd=$(aws ssm send-command --document-name AWS-RunShellScript --instance-ids "$id" --comment "copy users dev -> app" \
  --parameters "$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]]}))' "$REMOTE")" \
  --query Command.CommandId --output text)
status=0
aws ssm wait command-executed --command-id "$cmd" --instance-id "$id" 2>/dev/null || status=1
aws ssm get-command-invocation --command-id "$cmd" --instance-id "$id" \
  --query '[Status, StandardOutputContent, StandardErrorContent]' --output text
exit $status
