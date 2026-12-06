#!/bin/sh
# Restore a dump into a scratch database and check it: same migration revision as the live
# database, and the main tables readable. The scratch database is always dropped afterwards.
set -eu
. /scripts/common.sh

dump=$1
scratch=restore_check
trap 'dropdb --if-exists "$scratch" >/dev/null 2>&1 || true' EXIT

dropdb --if-exists "$scratch"
createdb "$scratch"
pg_restore --no-owner --exit-on-error -d "$scratch" "$dump"

live=$(psql -d "$POSTGRES_DB" -tAc "select version_num from alembic_version")
restored=$(psql -d "$scratch" -tAc "select version_num from alembic_version")
if [ "$live" != "$restored" ]; then
  log error "Restore check failed: revision $restored in the dump, $live in the database"
  exit 1
fi
counts=$(psql -d "$scratch" -tAc \
  "select (select count(*) from organizations) || ' organizations, ' ||
          (select count(*) from dmarc_reports) || ' reports'")
log info "Restore check passed: the dump restores cleanly ($counts, revision $restored)"
