#!/usr/bin/env bash
# For a human, on the Mac: rotate the Anthropic key that app.earthgrep.com and dev.earthgrep.com use.
# Run `aws login --profile earthgrep-mgmt` alone first.
#   infra/aws/rotate-anthropic-key.sh              paste the new key (input hidden)
#   infra/aws/rotate-anthropic-key.sh --fallback   the same for ANTHROPIC_API_KEY_FALLBACK
# 1. Tests the key against the Anthropic API (the model list, free), so a wrong paste never reaches the VMs.
# 2. Stores it in earthgrep/shared/<NAME> with put-secret.sh (the value never goes into argv, history, logs or git).
# 3. deploy.sh refresh: both stacks on every App VM re-read their secrets and restart on the commit they already run.
# 4. deploy.sh keycheck: each agents container calls the API with the key it now has; only the last 4 chars are shown.
# Luka's lab has its own key (`sudo eg-set-key` on eg-lab-luka) and is not touched. Runbook: infra/aws/tunnel.md.
set -euo pipefail
export AWS_PROFILE="${AWS_PROFILE:-earthgrep-mgmt}" AWS_REGION="${AWS_REGION:-us-west-2}" AWS_PAGER=""
cd "$(dirname "$0")/../.."
NAME=ANTHROPIC_API_KEY
case ${1:-} in
  "") ;;
  --fallback) NAME=ANTHROPIC_API_KEY_FALLBACK ;;
  *) sed -n '2,10p' "$0"; exit 2 ;;
esac

# Log-in check before asking for the key. put-secret.sh checks the account again.
command aws --cli-connect-timeout 2 sts get-caller-identity --query Account --output text >/dev/null 2>&1 || {
  echo "not logged in: run  aws login --profile $AWS_PROFILE  on its own, then this again" >&2; exit 1; }

[ -t 0 ] || { echo "run this in a terminal: it asks for the key with hidden input" >&2; exit 2; }
IFS= read -r -s -p "New $NAME (input hidden, paste, then Enter): " key; echo
key="${key//[[:space:]]/}"
case $key in
  sk-ant-*) ;;
  *) echo "that does not look like an Anthropic key (sk-ant-...). Nothing changed." >&2; exit 2 ;;
esac

# The key goes to curl in a header file in a private temp dir (mode 700, deleted on exit), never in argv.
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
(umask 077; printf 'x-api-key: %s\n' "$key" > "$tmp/h")
code=$(curl -4 -sS -o /dev/null -w '%{http_code}' --max-time 20 -H @"$tmp/h" -H 'anthropic-version: 2023-06-01' \
  'https://api.anthropic.com/v1/models?limit=1') || code=000
rm -f "$tmp/h"
[ "$code" = 200 ] || {
  echo "Anthropic answered HTTP $code for this key (401 = wrong or revoked key, 000 = no connection). Nothing changed." >&2
  exit 1; }
echo "1/4 key ...${key: -4} works (Anthropic API: HTTP 200)"

printf '%s' "$key" | infra/aws/put-secret.sh "shared/$NAME" | sed 's/^/2\/4 /'
unset key

echo "3/4 restarting dev and app on every App VM with the new key (a few minutes) ..."
infra/aws/app/deploy.sh refresh

echo "4/4 what the running agents use (only the last 4 characters of each key):"
infra/aws/app/deploy.sh keycheck
echo "done: both stacks should show $NAME: ...<same 4 characters as step 1> -> 200 OK"
