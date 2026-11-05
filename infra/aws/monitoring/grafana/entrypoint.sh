#!/bin/sh
set -eu
test -s "$MONITOR_DB_PASSWORD_FILE" || { echo 'Missing monitoring database password file' >&2; exit 1; }
MONITOR_DB_PASSWORD=$(cat "$MONITOR_DB_PASSWORD_FILE")
export MONITOR_DB_PASSWORD
exec /run.sh
