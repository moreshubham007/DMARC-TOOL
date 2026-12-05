#!/bin/sh
# One backup: a PostgreSQL dump and the raw report files, then a test restore of the dump.
# Files are only kept (and last-success updated) if the restore check passes.
set -eu
. /scripts/common.sh

stamp=$(date -u +%Y%m%dT%H%M%SZ)
umask 077
# Written under a temporary name and renamed only after the restore check, so a failed or
# interrupted run never leaves a file that looks like a good backup.
db_tmp="$BACKUP_DIR/.db-$stamp.partial"
files_tmp="$BACKUP_DIR/.files-$stamp.partial"
trap 'rm -f "$db_tmp" "$files_tmp"' EXIT
pg_dump -Fc -d "$POSTGRES_DB" -f "$db_tmp"
tar -czf "$files_tmp" -C /data .
sh /scripts/verify.sh "$db_tmp"
mv "$db_tmp" "$BACKUP_DIR/db-$stamp.dump"
mv "$files_tmp" "$BACKUP_DIR/files-$stamp.tar.gz"

keep=${BACKUP_KEEP_DAYS:-14}
find "$BACKUP_DIR" -maxdepth 1 \( -name 'db-*.dump' -o -name 'files-*.tar.gz' \) -mtime +"$keep" -delete
date -u +%s > "$BACKUP_DIR/last-success"
log info "Backup $stamp done (database $(wc -c < "$BACKUP_DIR/db-$stamp.dump") bytes, files $(wc -c < "$BACKUP_DIR/files-$stamp.tar.gz") bytes)"
