#!/usr/bin/env sh
# Restore the production database and the equipment photos from a backup made by backup.sh.
#
#   ./deploy/restore.sh backups/logistics-20261212-020000.tar.gz --yes
#
# THIS REPLACES ALL CURRENT DATA: the database, and the photo files on the media volume, are
# replaced by the contents of the backup (photos added since are removed), so it refuses to run
# without --yes. The API and worker are stopped while it runs and started again afterwards.
#
# The backup is opened and checked before anything is stopped or changed, so a wrong or damaged file
# leaves the running system alone.
#
# An older database-only backup (logistics-*.sql.gz, made before photos existed) is still accepted;
# it restores the database and leaves the photo volume as it is.
#
# Needs TMPDIR (default /tmp) to have room for an unpacked copy of the backup.

set -eu

cd "$(dirname "$0")/.."

FILE="${1:-}"
CONFIRM="${2:-}"
if [ -z "$FILE" ] || [ ! -f "$FILE" ]; then
  echo "Usage: $0 <backup-file.tar.gz> --yes" >&2
  exit 1
fi
if [ "$CONFIRM" != "--yes" ]; then
  echo "This replaces ALL data (the database and the photo files) with the contents of $FILE." >&2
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
MEDIA_BACKEND="${MEDIA_BACKEND:-filesystem}"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/logistics-restore.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
trap 'exit 1' INT TERM HUP

# --- Open and check the backup, before touching anything ---------------------------------------
UNREADABLE="$FILE could not be opened (damaged, or not made by backup.sh?). Nothing was changed."
case "$FILE" in
  *.tar.gz | *.tgz)
    echo "Reading $FILE..."
    tar -C "$WORK" -xzf - < "$FILE" || { echo "$UNREADABLE" >&2; exit 1; }
    ;;
  *.sql.gz)
    echo "Reading $FILE (an older, database-only backup)..."
    gunzip -c "$FILE" > "$WORK/database.sql" || { echo "$UNREADABLE" >&2; exit 1; }
    ;;
  *)
    echo "Not a backup made by backup.sh: expected a .tar.gz (or an older .sql.gz) file." >&2
    exit 1
    ;;
esac
if [ ! -s "$WORK/database.sql" ]; then
  echo "$FILE has no database dump in it, so it is not a usable backup. Nothing was changed." >&2
  exit 1
fi

RESTORE_PHOTOS=no
if [ -d "$WORK/media" ]; then
  if [ "$MEDIA_BACKEND" = "filesystem" ]; then
    RESTORE_PHOTOS=yes
  else
    echo "MEDIA_BACKEND=$MEDIA_BACKEND: this backup holds photo files, but photos are kept in a bucket," \
      "so they are not restored." >&2
  fi
else
  echo "This backup holds no photo files: the media volume is left as it is." \
    "Afterwards, remove any files nothing refers to with:" >&2
  echo "  $COMPOSE exec api python manage.py prune_item_images --min-age-hours 0" >&2
fi

# --- Replace the current data --------------------------------------------------------------------
echo "Stopping the API and worker..."
$COMPOSE stop web api worker

echo "Restoring the database..."
# ON_ERROR_STOP makes psql fail loudly rather than leave a half-restored database unnoticed. Its
# normal output (the dump's setval calls) is discarded; errors still show, on stderr.
$COMPOSE exec -T db psql --username "$DB_USER" --dbname "$DB_NAME" \
  --set ON_ERROR_STOP=1 --quiet < "$WORK/database.sql" > /dev/null

if [ "$RESTORE_PHOTOS" = "yes" ]; then
  echo "Restoring the photos..."
  tar -C "$WORK/media" -cf - . > "$WORK/media.tar"
  # A throwaway container of the api image runs as the app user (uid 10001), so the restored files
  # belong to it, exactly as when the API wrote them. The volume is emptied first, so a photo added
  # since the backup does not linger. MEDIA_ROOT comes from the compose file; ${MEDIA_ROOT:?} stops
  # the shell before `find` runs on an empty path.
  # shellcheck disable=SC2016 # the single quotes are intended: the container's shell expands MEDIA_ROOT
  if ! $COMPOSE run --rm --no-deps -T api \
    sh -c 'find "${MEDIA_ROOT:?}" -mindepth 1 -delete && tar -C "$MEDIA_ROOT" -xf -' \
    < "$WORK/media.tar"; then
    echo "The database was restored, but the photos could not be. Fix the cause and run this again." >&2
    exit 1
  fi
fi

echo "Starting the stack..."
$COMPOSE up -d
echo "Restore complete."
