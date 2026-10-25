#!/usr/bin/env bash
# Installed on every VM as /opt/earthgrep/set-secret.sh (by deploy-vm.sh). Writes ONE value into /opt/earthgrep/.env
# (root, 600) without echoing it. Values never pass through argv, logs or git.
#   sudo set-secret.sh NAME                   prompt on the terminal (hidden); needs ssh -t
#   sudo set-secret.sh --stdin NAME           read the value from the first line of stdin (infra/gcp/set-secret.sh)
#   sudo set-secret.sh --hash-password [--stdin]
#                                             read the app password (twice on a terminal), store only its argon2id
#                                             hash as EARTHGREP_APP_PASSWORD_HASH
#   sudo set-secret.sh --generate NAME...     set each NAME to 32 random bytes (hex) unless it already has a value
#   sudo set-secret.sh --get NAME             print the value into a pipe (VM -> VM copy); refuses a terminal
#   sudo set-secret.sh --status               every key in .env and whether it is set (no values)
set -euo pipefail
ENV_FILE=/opt/earthgrep/.env
ALLOWED=" POSTGRES_PASSWORD REDIS_PASSWORD SEARCH_INTERNAL_TOKEN EARTHGREP_SESSION_SECRET ANTHROPIC_API_KEY \
CLOUDFLARE_TUNNEL_TOKEN EARTHGREP_APP_PASSWORD_HASH EG_TEST_SECRET OSM_ADMIN_PASSWORD OSM_READER_PASSWORD \
EARTHGREP_OSM_DSN "   # EG_TEST_SECRET: harmless, for testing the path

die() { echo "set-secret: $*" >&2; exit 2; }
[ "$(id -u)" = 0 ] || die "run with sudo"
touch "$ENV_FILE" && chmod 600 "$ENV_FILE"
check_name() { [[ "$ALLOWED" == *" $1 "* ]] || die "unknown secret name '$1' (allowed:$ALLOWED)"; }
env_get() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | sed -e "s/^'\(.*\)'\$/\1/"; }
env_set() {
  [ -n "$2" ] || die "empty value, $1 not written"
  [[ "$2" != *"'"* && "$2" != *$'\n'* ]] || die "value contains a quote or newline"
  local tmp
  tmp=$(mktemp /opt/earthgrep/.env.XXXXXX)
  { grep -v "^$1=" "$ENV_FILE" || true; printf "%s='%s'\n" "$1" "$2"; } >"$tmp"
  chmod 600 "$tmp" && mv "$tmp" "$ENV_FILE"
  echo "set-secret: $1 written to $ENV_FILE (${#2} chars)" >&2
}
read_value() {  # $1 = prompt; reads from the terminal (hidden) or, with STDIN=1, from stdin
  local v
  if [ "${STDIN:-0}" = 1 ]; then IFS= read -r v || true
  else
    [ -t 0 ] || die "no terminal: use 'gcloud compute ssh ... -- -t' or --stdin"
    IFS= read -r -s -p "$1 (input hidden): " v; echo >&2
  fi
  v=${v%$'\r'}
  [ -n "$v" ] || die "empty value"
  printf '%s' "$v"
}

STDIN=0
case "${1:-}" in
  --status)
    while IFS= read -r line; do
      k=${line%%=*}; v=${line#*=}
      if [ "$v" = "''" ] || [ -z "$v" ]; then echo "$k: EMPTY"; else echo "$k: set"; fi
    done < <(grep -E '^[A-Z0-9_]+=' "$ENV_FILE")
    ;;
  --get)
    check_name "${2:-}"; [ ! -t 1 ] || die "--get only writes into a pipe"
    v=$(env_get "$2"); [ -n "$v" ] || die "$2 is empty"; printf '%s\n' "$v"
    ;;
  --generate)
    shift
    for n in "$@"; do
      check_name "$n"
      if [ -n "$(env_get "$n")" ]; then echo "set-secret: $n already set, kept" >&2
      else v=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'); env_set "$n" "$v"; fi
    done
    ;;
  --hash-password)
    [ "${2:-}" = --stdin ] && STDIN=1
    pw=$(read_value "App password")
    if [ "$STDIN" = 0 ]; then again=$(read_value "Repeat"); [ "$again" = "$pw" ] || die "passwords differ"; fi
    hash=$(printf '%s' "$pw" | python3 -c 'import sys, argon2; print(argon2.PasswordHasher().hash(sys.stdin.read()))')
    env_set EARTHGREP_APP_PASSWORD_HASH "$hash"
    ;;
  --stdin)
    STDIN=1; check_name "${2:-}"; v=$(read_value "$2"); env_set "$2" "$v"
    ;;
  -*|"")
    sed -n '2,13p' "$0" >&2; exit 2
    ;;
  *)
    check_name "$1"; v=$(read_value "$1"); env_set "$1" "$v"
    ;;
esac
