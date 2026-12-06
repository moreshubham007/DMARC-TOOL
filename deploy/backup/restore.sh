#!/bin/sh
# Replace the database and raw report files with a backup. DESTRUCTIVE: everything written
# since that backup is lost. Stop the app first (DEPLOYMENT.md, "Restore from a backup").
#   restore.sh 20261206T020000Z
set -eu
. /scripts/common.sh

stamp=${1:?usage: restore.sh <stamp>, e.g. 20261206T020000Z (see ls backups/)}
dump="$BACKUP_DIR/db-$stamp.dump"
files="$BACKUP_DIR/files-$stamp.tar.gz"
[ -f "$dump" ] || { log error "No $dump"; exit 1; }
[ -f "$files" ] || { log error "No $files"; exit 1; }

# A damaged archive fails here, before the real database is touched.
pg_restore --list "$dump" >/dev/null

log info "Restoring database from $dump"
dropdb --force --maintenance-db=postgres "$POSTGRES_DB"
createdb --maintenance-db=postgres "$POSTGRES_DB"
pg_restore --no-owner --exit-on-error -d "$POSTGRES_DB" "$dump"

log info "Restoring raw report files from $files"
find /data -mindepth 1 -delete
tar -xzpf "$files" -C /data

log info "Restore of $stamp finished; start the app again"
