#!/usr/bin/env bash
# On a box, as root, at boot (and after a secret changes): read Earthgrep secrets from AWS Secrets Manager with the
# instance role and merge them into a root-only env file as NAME=value, never printing a value. Secrets are named
# earthgrep/<scope>/<NAME> (scope shared, app or dev; NAME is the env var). Lines the file already has for other
# names are kept; a secret with no value yet, or that cannot be read right now, leaves its line as it was.
#   fetch-secrets.sh /opt/earthgrep/app/.env shared app                    every shared + app secret
#   fetch-secrets.sh /opt/earthgrep/dev/.env shared dev
#   fetch-secrets.sh /opt/earthgrep/tunnel.env shared/CLOUDFLARE_TUNNEL_TOKEN   one secret only
# Needs aws CLI v2 and, on the instance role, secretsmanager:GetSecretValue on secret:earthgrep/<scope>/* plus
# secretsmanager:ListSecrets (for whole scopes). Runbook: infra/aws/tunnel.md.
set -euo pipefail
export AWS_REGION="${AWS_REGION:-us-west-2}" AWS_PAGER=""
FILE=${1:?usage: fetch-secrets.sh ENV_FILE SCOPE|SCOPE/NAME...}
shift
[ $# -gt 0 ] || { echo "usage: fetch-secrets.sh ENV_FILE SCOPE|SCOPE/NAME..." >&2; exit 2; }

ids=()
for arg in "$@"; do
  if [[ "$arg" == */* ]]; then
    ids+=("earthgrep/$arg")
  else
    # list-secrets name filters match by prefix; the trailing slash keeps "app" from matching "apps"
    found="$(aws secretsmanager list-secrets --filters "Key=name,Values=earthgrep/$arg/" \
      --query 'SecretList[].Name' --output text)" || { echo "cannot list earthgrep/$arg/ (file unchanged)" >&2; exit 1; }
    for id in $found; do [ "$id" = None ] || ids+=("$id"); done
  fi
done

umask 077
touch "$FILE"; chmod 600 "$FILE"
for id in "${ids[@]}"; do
  var="${id##*/}"
  [[ "$var" =~ ^[A-Z_][A-Z0-9_]*$ ]] || { echo "$FILE: skipped $id (not an env var name)"; continue; }
  if value="$(aws secretsmanager get-secret-value --secret-id "$id" --query SecretString --output text 2>/dev/null)" \
      && [ -n "$value" ] && [ "$value" != None ]; then
    tmp="$(mktemp "$FILE.XXXXXX")"
    { grep -v "^$var=" "$FILE" || true; printf '%s=%s\n' "$var" "$value"; } > "$tmp"
    mv "$tmp" "$FILE"
    echo "$FILE: $var set"
  else
    echo "$FILE: $var skipped ($id has no value or is not readable; line unchanged)"
  fi
done
unset value
