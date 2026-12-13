#!/usr/bin/env bash
#
# Nightly database dump with a failure mode that cannot eat the previous backups.
#
# The naive one-liner
#     docker exec ... pg_dump | gzip > f && find ... -delete
# is unsafe: if pg_dump or docker fails, gzip still exits 0 on empty input and
# writes a valid empty archive, and the retention delete then runs against a
# directory whose newest entry is worthless. After a few such nights every good
# dump is gone.
#
# Here: pipefail makes a failed dump fail the pipeline, the archive is written to
# a temp file and only published after it is verified, and retention runs only
# after a successful publish.
#
# Cron: 15 3 * * * /home/ubuntu/jobetl/ops/backup-db.sh >> /home/ubuntu/jobetl/logs/backup.log 2>&1

set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/home/ubuntu/backups}"
CONTAINER="${CONTAINER:-jobetl-postgres}"
DB_USER="${POSTGRES_USER:-jobetl_user}"
DB_NAME="${POSTGRES_DB:-jobetl}"
KEEP_DAYS="${KEEP_DAYS:-14}"

mkdir -p "$BACKUP_DIR"

stamp="$(date -u +%Y-%m-%dT%H%M%SZ)"
target="$BACKUP_DIR/jobetl-${stamp}.dump.gz"
tmp="$(mktemp "${BACKUP_DIR}/.jobetl-XXXXXX.partial")"
trap 'rm -f "$tmp"' EXIT

echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) dumping ${DB_NAME} from ${CONTAINER}"

# pipefail is set above, so a failing pg_dump/docker aborts before gzip's exit
# status can mask it.
docker exec "$CONTAINER" pg_dump -U "$DB_USER" -Fc "$DB_NAME" | gzip -9 > "$tmp"

# An empty or truncated archive must never be published.
if [ ! -s "$tmp" ]; then
    echo "refusing to publish an empty dump" >&2
    exit 1
fi
if ! gzip -t "$tmp" 2>/dev/null; then
    echo "refusing to publish a corrupt archive" >&2
    exit 1
fi

mv "$tmp" "$target"
trap - EXIT
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) wrote $target ($(du -h "$target" | cut -f1))"

# Retention only runs after a verified publish.
find "$BACKUP_DIR" -maxdepth 1 -name 'jobetl-*.dump.gz' -type f -mtime "+${KEEP_DAYS}" -print -delete
