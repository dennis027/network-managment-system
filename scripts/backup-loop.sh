#!/bin/sh
# Periodic logical backups (pg_dump custom format) with age-based pruning.
# Backups contain ENCRYPTED credentials; they are useless without FIELD_ENCRYPTION_KEYS, so store the
# keys separately from the backups. Restore: see docs/deployment.md.
set -eu
umask 077
while true; do
  ts=$(date -u +%Y%m%dT%H%M%SZ)
  out="/backups/${PGDATABASE}_${ts}.dump"
  if pg_dump --format=custom --no-owner --file="${out}.partial"; then
    mv "${out}.partial" "${out}"
    echo "backup written: ${out}"
  else
    rm -f "${out}.partial"
    echo "backup FAILED at ${ts}" >&2
  fi
  find /backups -name "*.dump" -type f -mtime "+${BACKUP_RETENTION_DAYS}" -delete
  sleep "${BACKUP_INTERVAL_SECONDS}"
done
