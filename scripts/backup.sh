#!/usr/bin/env bash
# Nightly backup: Postgres dump + uploaded documents. Keeps the last 14 days.
# crontab: 30 3 * * * /opt/fatura-lens/scripts/backup.sh >> /var/log/fatura-backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")/.."
DEST="${BACKUP_DIR:-/var/backups/fatura-lens}"
STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$DEST"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
"${COMPOSE[@]}" exec -T db pg_dump -U fatura -d fatura --format=custom > "$DEST/db-$STAMP.dump"
tar -czf "$DEST/storage-$STAMP.tar.gz" storage
find "$DEST" -type f -mtime +14 -delete
echo "backup $STAMP done"
