#!/usr/bin/env bash
# Daily backup: PostgreSQL dump + uploaded documents -> /srv/data/backups
# Keeps the last 7 backups. Schedule with cron (see README).
set -euo pipefail
cd "$(dirname "$0")/.."
source .env
STAMP=$(date +%Y%m%d-%H%M%S)
DEST=/srv/data/backups
mkdir -p "$DEST"

docker compose exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > "$DEST/db-$STAMP.sql.gz"
tar -czf "$DEST/documents-$STAMP.tar.gz" -C /srv/data documents

# Retention: delete everything except the 7 newest backups of each type
ls -1t "$DEST"/db-*.sql.gz        | tail -n +8 | xargs -r rm -f
ls -1t "$DEST"/documents-*.tar.gz | tail -n +8 | xargs -r rm -f

echo "$(date -Is) backup OK: db-$STAMP.sql.gz, documents-$STAMP.tar.gz"
