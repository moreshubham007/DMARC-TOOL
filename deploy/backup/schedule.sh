#!/bin/sh
# The backup service's loop: back up once a day at BACKUP_HOUR (UTC), and right away if no
# backup has succeeded yet. A failed run is retried an hour later.
set -u
. /scripts/common.sh

hour=${BACKUP_HOUR:-2}
log info "Backups daily at ${hour}:00 UTC into $BACKUP_DIR, kept ${BACKUP_KEEP_DAYS:-14} days"
while :; do
  today=$(date -u +%Y%m%d)
  done_today=$(find "$BACKUP_DIR" -maxdepth 1 -name "db-${today}T*.dump" | head -n 1)
  if [ ! -f "$BACKUP_DIR/last-success" ] ||
     { [ -z "$done_today" ] && [ "$(date -u +%H | sed 's/^0//')" -ge "$hour" ]; }; then
    sh /scripts/backup.sh || log error "Backup failed; retrying in an hour"
  fi
  sleep 3600
done
