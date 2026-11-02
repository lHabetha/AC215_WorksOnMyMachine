#!/usr/bin/env bash
# Set the shared password of one stack's password screen (app or dev) from a laptop:
#   infra/aws/app/set-password.sh dev     asks for the password (not echoed), stores only its argon2id hash in
#                                         Secrets Manager earthgrep/<stack>/EARTHGREP_APP_PASSWORD_HASH
#   infra/aws/app/set-password.sh lab-luka   the same for an agent lab (luka.earthgrep.com, infra/aws/lab/README.md)
# Then `infra/aws/app/deploy.sh dev` (or `release`) so the VMs pick it up. The password itself is never stored.
set -euo pipefail
STACK=${1:?usage: set-password.sh app|dev|lab-<name>}
case $STACK in app | dev) HOST=$STACK ;; lab-[a-z]*) HOST=${STACK#lab-} ;; *) echo "stack must be app, dev or lab-<name>" >&2; exit 2 ;; esac
export AWS_PROFILE=${AWS_PROFILE:-earthgrep-mgmt} AWS_REGION=${AWS_REGION:-us-west-2} AWS_PAGER=""
# IPv6 to AWS is black-holed on Linus's Mac network: without a short connect timeout the CLI waits minutes per call.
aws() { command aws --cli-connect-timeout 2 "$@"; }
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
[ "$ACCOUNT" = 094028239533 ] || { echo "refusing: profile $AWS_PROFILE is account $ACCOUNT" >&2; exit 1; }

read -rsp "New password for $HOST.earthgrep.com: " pw1 && echo
read -rsp "Again: " pw2 && echo
[ "$pw1" = "$pw2" ] || { echo "passwords differ" >&2; exit 1; }
[ ${#pw1} -ge 10 ] || { echo "use at least 10 characters" >&2; exit 1; }
tmp=$(mktemp) && chmod 600 "$tmp" && trap 'rm -f "$tmp"' EXIT
# The same hasher the API verifies with (argon2-cffi defaults, src/api/earthgrep_api/session.py).
PW="$pw1" uv run --quiet --no-project --with argon2-cffi python -c \
  'import os; from argon2 import PasswordHasher; print(PasswordHasher().hash(os.environ["PW"]), end="")' >"$tmp"
aws secretsmanager put-secret-value --secret-id "earthgrep/$STACK/EARTHGREP_APP_PASSWORD_HASH" \
  --secret-string "file://$tmp" --query VersionId --output text >/dev/null
case $STACK in
  dev | app) next="infra/aws/app/deploy.sh $([ "$STACK" = dev ] && echo dev || echo release)" ;;
  *) next="EG_LAB=$HOST infra/aws/lab/deploy.sh main   (any deploy or reboot picks it up)" ;;
esac
echo "stored the hash in earthgrep/$STACK/EARTHGREP_APP_PASSWORD_HASH; now run: $next"
