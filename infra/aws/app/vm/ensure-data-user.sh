#!/usr/bin/env bash
# Runs ON an AWS App VM, as root (called by deploy-stack.sh). Makes sure the data box has this stack's Postgres role
# earthgrep_<stack> (password earthgrep/<stack>/POSTGRES_PASSWORD), owning database earthgrep_<stack>, which nobody
# else may connect to. Logs in as the admin (user postgres, earthgrep/shared/POSTGRES_ADMIN_PASSWORD). Idempotent;
# the password is re-set every time, so rotating the secret + redeploying applies it. Redis needs nothing per stack:
# one password, the stack's DB number (0 = app, 1 = dev) is in REDIS_URL.
# psql runs in a throwaway postgres:16 container (no client on the VM). Secrets go in through the environment and psql
# variables, never through a command line or SQL text.
set -euo pipefail
STACK=${1:?usage: ensure-data-user.sh app|dev}
source "${EG_ROOT:-/opt/earthgrep}/vm.env"   # AWS_REGION EG_DATA_HOST
log() { echo "$(date -u +%FT%TZ) [ensure-data-user $STACK] $*"; }
secret() { aws secretsmanager get-secret-value --region "$AWS_REGION" --secret-id "$1" --query SecretString --output text; }
NAME=earthgrep_$STACK

PGPASSWORD=$(secret earthgrep/shared/POSTGRES_ADMIN_PASSWORD)
PW=$(secret "earthgrep/$STACK/POSTGRES_PASSWORD")
export PGPASSWORD PW
docker run --rm -i --network host -e PGPASSWORD -e PW postgres:16 \
  sh -c 'psql -qX -v ON_ERROR_STOP=1 -v name="$0" -v pw="$PW" -h "$1" -p 5432 -U postgres -d postgres' \
  "$NAME" "$EG_DATA_HOST" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN', :'name') WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'name')
\gexec
SELECT format('ALTER ROLE %I LOGIN PASSWORD %L', :'name', :'pw')
\gexec
SELECT format('CREATE DATABASE %I', :'name') WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'name')
\gexec
SELECT format('ALTER DATABASE %I OWNER TO %I', :'name', :'name')
\gexec
SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', :'name')
\gexec
SQL
log "postgres role + database $NAME ready"
