#!/usr/bin/env sh
# Restore the production database from a backup made by backup.sh.
#
#   ./deploy/restore.sh backups/logistics-20261212-020000.sql.gz --yes
#
# THIS REPLACES ALL CURRENT DATA in the database with the contents of the backup, so it refuses to
# run without --yes. The API and worker are stopped while it runs and started again afterwards.

set -eu

cd "$(dirname "$0")/.."

FILE="${1:-}"
CONFIRM="${2:-}"
if [ -z "$FILE" ] || [ ! -f "$FILE" ]; then
  echo "Usage: $0 <backup-file.sql.gz> --yes" >&2
  exit 1
fi
if [ "$CONFIRM" != "--yes" ]; then
  echo "This replaces ALL data in the database with the contents of $FILE." >&2
  echo "Run again with --yes to continue." >&2
  exit 1
fi

COMPOSE="docker compose -f compose.prod.yaml"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
DB_USER="${POSTGRES_USER:-tracker}"
DB_NAME="${POSTGRES_DB:-tracker}"

echo "Stopping the API and worker..."
$COMPOSE stop web api worker

echo "Restoring $FILE..."
# ON_ERROR_STOP makes psql fail loudly rather than leave a half-restored database unnoticed.
gunzip -c "$FILE" | $COMPOSE exec -T db psql --username "$DB_USER" --dbname "$DB_NAME" \
  --set ON_ERROR_STOP=1 --quiet

echo "Starting the stack..."
$COMPOSE up -d
echo "Restore complete."
