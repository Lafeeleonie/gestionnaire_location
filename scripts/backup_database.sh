#!/bin/sh
# Sauvegarde complète et régulière de la base MariaDB dans le volume persistant.
set -u

: "${DB_HOST:?DB_HOST doit être défini}"
: "${DB_PORT:=3306}"
: "${DB_NAME:?DB_NAME doit être défini}"
: "${DB_USER:?DB_USER doit être défini}"

BACKUP_DIR="${DB_BACKUP_DIR:-/app/data/sauvegardes_bdd}"
INTERVAL_SECONDS="${DB_BACKUP_INTERVAL_SECONDS:-86400}"
RETENTION_DAYS="${DB_BACKUP_RETENTION_DAYS:-30}"

case "$INTERVAL_SECONDS" in
  ''|*[!0-9]*) echo "DB_BACKUP_INTERVAL_SECONDS doit être un entier positif." >&2; exit 1 ;;
esac
case "$RETENTION_DAYS" in
  ''|*[!0-9]*) echo "DB_BACKUP_RETENTION_DAYS doit être un entier positif ou nul." >&2; exit 1 ;;
esac

if command -v mariadb-dump >/dev/null 2>&1; then
  DUMP_COMMAND=mariadb-dump
else
  DUMP_COMMAND=mysqldump
fi

umask 077
mkdir -p "$BACKUP_DIR"

backup_database() {
  timestamp="$(date '+%Y-%m-%d_%H-%M-%S')"
  raw_file="$BACKUP_DIR/.location_${timestamp}.sql.tmp"
  compressed_file="$BACKUP_DIR/.location_${timestamp}.sql.gz.tmp"
  destination="$BACKUP_DIR/location_${timestamp}.sql.gz"

  echo "[$(date '+%Y-%m-%d %H:%M:%S')] Début de la sauvegarde MariaDB."
  if "$DUMP_COMMAND" --host="$DB_HOST" --port="$DB_PORT" --user="$DB_USER" \
      --single-transaction --quick --routines --events --triggers --no-tablespaces \
      "$DB_NAME" > "$raw_file" && gzip -c "$raw_file" > "$compressed_file"; then
    rm -f "$raw_file"
    mv "$compressed_file" "$destination"
    find "$BACKUP_DIR" -type f -name 'location_*.sql.gz' -mtime +"$RETENTION_DAYS" -delete
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Sauvegarde terminée : $destination"
  else
    rm -f "$raw_file" "$compressed_file"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Échec de la sauvegarde MariaDB." >&2
    return 1
  fi
}

while true; do
  backup_database || true
  sleep "$INTERVAL_SECONDS"
done
