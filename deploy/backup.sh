#!/usr/bin/env sh
# Back up the production database and the equipment photos into one compressed, timestamped archive.
#
#   ./deploy/backup.sh                  writes ./backups/logistics-YYYYMMDD-HHMMSS.tar.gz
#   BACKUP_DIR=/mnt/backups KEEP_DAYS=30 ./deploy/backup.sh
#
# The archive holds database.sql (a pg_dump) and media/ (a copy of the photo volume). One file means
# the database and the photos it refers to cannot drift apart; restore.sh puts both back. The
# database is dumped first and the photos copied second, so a photo uploaded while the backup runs
# can at worst be a file that no row refers to (prune_item_images removes it), never a row whose
# file is missing.
#
# With MEDIA_BACKEND=gcs the photos are in a Cloud Storage bucket, which this script cannot see:
# the archive then holds the database only, and the bucket needs its own protection (object
# versioning, or backups of the bucket). See deploy/README.md.
#
# Run it from the repository root on the host that runs compose.prod.yaml (a nightly cron entry is
# enough). Copy the files somewhere else too: a backup on the same disk as the database is not a
# backup. The database and the photo volume are the only state that matters; the application images
# are rebuilt from git.

set -eu

cd "$(dirname "$0")/.."

BACKUP_DIR="${BACKUP_DIR:-./backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
COMPOSE="docker compose -f compose.prod.yaml"

# Read the settings the same way the stack does.
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
DB_USER="${POSTGRES_USER:-tracker}"
DB_NAME="${POSTGRES_DB:-tracker}"
MEDIA_BACKEND="${MEDIA_BACKEND:-filesystem}"

mkdir -p "$BACKUP_DIR"
FILE="$BACKUP_DIR/logistics-$(date +%Y%m%d-%H%M%S).tar.gz"

# Assemble the archive in a scratch directory beside the backups (not /tmp, which may be small),
# and always clean it up: it holds a plain-text copy of the database.
WORK="$(mktemp -d "$BACKUP_DIR/.work.XXXXXX")"
trap 'rm -rf "$WORK" "$FILE.partial"' EXIT
trap 'exit 1' INT TERM HUP

# pg_dump runs inside the db container, so no client tools are needed on the host. Writing to a file
# (not a pipe) means a failed dump stops the script instead of being gzipped as if it were good.
echo "Dumping the database..."
$COMPOSE exec -T db pg_dump --username "$DB_USER" --dbname "$DB_NAME" --no-owner --clean --if-exists \
  > "$WORK/database.sql"
CONTENTS="database.sql"

if [ "$MEDIA_BACKEND" = "filesystem" ]; then
  # The photo volume is read from a throwaway container of the api image, so this works whether or
  # not the API is running, and needs nothing on the host. MEDIA_ROOT is set by the compose file
  # (single quotes: the container's shell expands it, not this one). tar exits 1 when a file changed
  # while it was read (an upload during the backup), which is not an error here; 2 or more is.
  echo "Copying the photos..."
  $COMPOSE run --rm --no-deps -T api sh -c 'tar -C "${MEDIA_ROOT:?}" -cf - . || [ $? -eq 1 ]' \
    > "$WORK/media.tar"
  mkdir "$WORK/media"
  # (Archives go through stdin/stdout, never `-f <path>`: GNU tar reads "C:/..." as a remote host.)
  tar -C "$WORK/media" -xf - < "$WORK/media.tar"
  rm "$WORK/media.tar"
  CONTENTS="$CONTENTS media"
  PHOTOS="$(find "$WORK/media" -type f | wc -l | tr -d ' ') photo file(s)"
else
  echo "MEDIA_BACKEND=$MEDIA_BACKEND: the photos are not on a volume, so they are not in this backup."
  PHOTOS="no photos"
fi

# Write to a partial file first so an interrupted backup is never mistaken for a good one.
# shellcheck disable=SC2086  # CONTENTS is a fixed, space-separated list of names
tar -C "$WORK" -czf - $CONTENTS > "$FILE.partial"
mv "$FILE.partial" "$FILE"
echo "Backup written: $FILE ($(du -h "$FILE" | cut -f1), database and $PHOTOS)"

# Drop old backups. The older database-only format (.sql.gz) ages out alongside the new one.
find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'logistics-*.tar.gz' -o -name 'logistics-*.sql.gz' \) \
  -mtime +"$KEEP_DAYS" -print -delete
