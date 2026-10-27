#!/usr/bin/env bash
# For a human, on the Mac: put one secret value into AWS Secrets Manager without it ever being shown, typed into
# argv, shell history, logs or git. The secret containers themselves are made by Pulumi (infra/aws); this only adds
# a new version to an existing one.
#   infra/aws/put-secret.sh shared/CLOUDFLARE_TUNNEL_TOKEN          paste the tunnel token (input hidden)
#   pbpaste | infra/aws/put-secret.sh shared/CLOUDFLARE_TUNNEL_TOKEN   ... or pipe it in
#   infra/aws/put-secret.sh shared/ANTHROPIC_API_KEY --keychain earthgrep-anthropic-ms2   from the macOS Keychain
#   infra/aws/put-secret.sh shared/ANTHROPIC_API_KEY_FALLBACK       the second Console key (own spending limit)
#   infra/aws/put-secret.sh --status                                which earthgrep/* secrets have a value
# Names are earthgrep/<scope>/<NAME> (scope shared|app|dev, NAME = env var). Boxes read them at boot with
# infra/aws/fetch-secrets.sh. Runbook: infra/aws/tunnel.md.
set -euo pipefail
export AWS_PROFILE="${AWS_PROFILE:-earthgrep-mgmt}" AWS_REGION="${AWS_REGION:-us-west-2}" AWS_PAGER=""
ACCOUNT=094028239533   # Earthgrep Management Account; never Linus's personal account (5085...)
# IPv6 to AWS is black-holed on this Mac's network: the CLI would wait 60 s per IPv6 address (several per endpoint,
# times retries) before trying IPv4. A short connect timeout makes it fall through to IPv4 in seconds.
aws() { command aws --cli-connect-timeout 2 "$@"; }

got="$(aws sts get-caller-identity --query Account --output text)" || {
  echo "not logged in: run  aws login --profile $AWS_PROFILE" >&2; exit 1; }
[ "$got" = "$ACCOUNT" ] || { echo "refusing: profile $AWS_PROFILE is account $got, expected $ACCOUNT" >&2; exit 1; }

if [ "${1:-}" = --status ]; then
  for id in $(aws secretsmanager list-secrets --filters Key=name,Values=earthgrep/ --query 'SecretList[].Name' \
      --output text | tr '\t' '\n' | sort); do
    v="$(aws secretsmanager list-secret-version-ids --secret-id "$id" \
      --query 'length(Versions[?contains(VersionStages, `AWSCURRENT`)])' --output text)"
    if [ "$v" = 1 ]; then echo "$id: has a value"; else echo "$id: empty"; fi
  done
  exit 0
fi

NAME=${1:?usage: put-secret.sh NAME [--keychain SERVICE] | --status}
ID="earthgrep/$NAME"
aws secretsmanager describe-secret --secret-id "$ID" --query Name --output text >/dev/null 2>&1 || {
  echo "$ID does not exist yet (Pulumi creates it, infra/aws)" >&2; exit 1; }

if [ "${2:-}" = --keychain ]; then
  value="$(security find-generic-password -s "${3:?--keychain needs a service name}" -w)"
elif [ -t 0 ]; then
  IFS= read -r -s -p "$ID (input hidden, Enter when done): " value; echo
else
  IFS= read -r value || true
fi
value="${value//[[:space:]]/}"   # tokens and keys never contain whitespace; a pasted newline would break them
[ -n "$value" ] || { echo "empty, nothing written" >&2; exit 2; }

# The value reaches the CLI through a file in a private temp dir (mode 700, deleted on exit), never in argv.
# Not file:///dev/stdin: the macOS aws CLI reads a pipe there as empty or hangs.
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
(umask 077; printf '%s' "$value" > "$tmp/v")
unset value
aws secretsmanager put-secret-value --secret-id "$ID" --secret-string "file://$tmp/v" \
  --query VersionId --output text >/dev/null
rm -rf "$tmp"
echo "$ID: stored (value not shown)"
