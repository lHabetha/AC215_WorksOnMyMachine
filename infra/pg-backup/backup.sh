#!/usr/bin/env bash
# backup.sh loop | once
#   loop: dump every night at $PG_BACKUP_HOUR_UTC (default 07 = 03:00 ET), forever. Idles if PG_BACKUP_BUCKET is empty.
#   once: dump now and exit non-zero on failure (proof / manual run: docker compose run --rm pg-backup once).
# Object: gs://$PG_BACKUP_BUCKET/backups/postgres/earthgrep-<UTC timestamp>.sql.gz (create-only; nothing is deleted).
set -euo pipefail

PGHOST=${PGHOST:-postgres}
BUCKET=${PG_BACKUP_BUCKET:-}
HOUR=${PG_BACKUP_HOUR_UTC:-07}
META=http://169.254.169.254/computeMetadata/v1   # GCE metadata server (IP, so container DNS does not matter)

# Every step is checked explicitly: bash ignores `set -e` inside a function called as `once || ...`.
once() {
  local ts tmp name size token
  ts=$(date -u +%Y%m%dT%H%M%SZ)
  tmp=$(mktemp)
  PGPASSWORD=$POSTGRES_PASSWORD pg_dump -h "$PGHOST" -U earthgrep -d earthgrep --no-owner | gzip -9 >"$tmp" ||
    { rm -f "$tmp"; echo "pg_dump failed" >&2; return 1; }
  size=$(stat -c %s "$tmp")
  name="backups/postgres/earthgrep-$ts.sql.gz"
  token=$(curl -fsS -H 'Metadata-Flavor: Google' "$META/instance/service-accounts/default/token" |
    sed -E 's/.*"access_token":"([^"]+)".*/\1/') || { rm -f "$tmp"; echo "no token" >&2; return 1; }
  curl -fsS -o /dev/null -X POST --data-binary @"$tmp" \
    -H "Authorization: Bearer $token" -H 'Content-Type: application/gzip' \
    "https://storage.googleapis.com/upload/storage/v1/b/$BUCKET/o?uploadType=media&name=${name//\//%2F}" ||
    { rm -f "$tmp"; echo "upload failed" >&2; return 1; }
  rm -f "$tmp"
  echo "$(date -u +%FT%TZ) backup ok: gs://$BUCKET/$name ($size bytes)"
}

case "${1:-loop}" in
  once)
    [ -n "$BUCKET" ] || { echo "PG_BACKUP_BUCKET is empty" >&2; exit 2; }
    once
    ;;
  loop)
    if [ -z "$BUCKET" ]; then
      echo "PG_BACKUP_BUCKET is empty: backups disabled (laptop)"
      exec sleep infinity
    fi
    echo "nightly backups at ${HOUR}:00 UTC to gs://$BUCKET/backups/postgres/"
    while true; do
      now=$(date -u +%s)
      next=$(date -u -d "today ${HOUR}:00" +%s)
      [ "$next" -gt "$now" ] || next=$(date -u -d "tomorrow ${HOUR}:00" +%s)
      sleep $((next - now))
      once || echo "$(date -u +%FT%TZ) backup FAILED" >&2
    done
    ;;
  *)
    echo "usage: backup.sh loop|once" >&2
    exit 2
    ;;
esac
