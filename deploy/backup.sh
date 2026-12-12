#!/usr/bin/env sh
# Back up the production database to a compressed, timestamped SQL file.
#
#   ./deploy/backup.sh                  writes ./backups/logistics-YYYYMMDD-HHMMSS.sql.gz
#   BACKUP_DIR=/mnt/backups KEEP_DAYS=30 ./deploy/backup.sh
#
# Run it from the repository root on the host that runs compose.prod.yaml (a nightly cron entry is
# enough). Copy the files somewhere else too: a backup on the same disk as the database is not a
# backup. The database is the only state that matters; the application images are rebuilt from git.

set -eu

cd "$(dirname "$0")/.."

BACKUP_DIR="${BACKUP_DIR:-./backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
COMPOSE="docker compose -f compose.prod.yaml"

# Read the database name and user the same way the stack does.
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
DB_USER="${POSTGRES_USER:-tracker}"
DB_NAME="${POSTGRES_DB:-tracker}"

mkdir -p "$BACKUP_DIR"
FILE="$BACKUP_DIR/logistics-$(date +%Y%m%d-%H%M%S).sql.gz"

# pg_dump runs inside the db container, so no client tools are needed on the host. Write to a
# partial file first so an interrupted backup is never mistaken for a good one.
$COMPOSE exec -T db pg_dump --username "$DB_USER" --dbname "$DB_NAME" --no-owner --clean --if-exists \
  | gzip > "$FILE.partial"
mv "$FILE.partial" "$FILE"
echo "Backup written: $FILE ($(du -h "$FILE" | cut -f1))"

# Drop old backups.
find "$BACKUP_DIR" -name 'logistics-*.sql.gz' -type f -mtime +"$KEEP_DAYS" -print -delete
