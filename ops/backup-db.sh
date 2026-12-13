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

# Take the credentials from the running container, not from shell defaults:
# compose bakes POSTGRES_USER/POSTGRES_DB on first init, so a .env override
# creates that role and database, and a hardcoded jobetl_user would make every
# scheduled dump fail. Explicit POSTGRES_USER/POSTGRES_DB still win.
container_env() {
    docker exec "$CONTAINER" printenv "$1" 2>/dev/null || true
}

DB_USER="${POSTGRES_USER:-$(container_env POSTGRES_USER)}"
DB_NAME="${POSTGRES_DB:-$(container_env POSTGRES_DB)}"
DB_USER="${DB_USER:-jobetl_user}"
DB_NAME="${DB_NAME:-jobetl}"
KEEP_DAYS="${KEEP_DAYS:-14}"

mkdir -p "$BACKUP_DIR"

stamp="$(date -u +%Y-%m-%dT%H%M%SZ)"
target="$BACKUP_DIR/jobetl-${stamp}.dump"
tmp="$(mktemp "${BACKUP_DIR}/.jobetl-XXXXXX.partial")"
trap 'rm -f "$tmp"' EXIT

echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) dumping ${DB_NAME} from ${CONTAINER}"

# -Fc is already compressed, so no gzip wrapper: the file goes straight into
# pg_restore, and gzip -9 would burn CPU on a 0.25-vCPU host for nothing.
# pipefail is set above, so a failing pg_dump aborts before anything is published.
docker exec "$CONTAINER" pg_dump -U "$DB_USER" -Fc -Z 9 "$DB_NAME" > "$tmp"

# An empty or truncated archive must never be published. Validation runs *inside*
# the container: the host installs Docker only, so there is no pg_restore binary
# here. `--list` only reads the table of contents, so it cannot see damaged or
# truncated table data — decode the whole archive instead (2.4 MB here).
if [ ! -s "$tmp" ]; then
    echo "refusing to publish an empty dump" >&2
    exit 1
fi
if ! docker exec -i "$CONTAINER" pg_restore --list < "$tmp" >/dev/null 2>&1; then
    echo "refusing to publish a corrupt archive (table of contents unreadable)" >&2
    exit 1
fi
if ! docker exec -i "$CONTAINER" pg_restore --file=/dev/null < "$tmp" >/dev/null 2>&1; then
    echo "refusing to publish a corrupt archive (data decode failed)" >&2
    exit 1
fi

mv "$tmp" "$target"
trap - EXIT
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) wrote $target ($(du -h "$target" | cut -f1))"

# Retention only runs after a verified publish.
find "$BACKUP_DIR" -maxdepth 1 -name 'jobetl-*.dump' -type f -mtime "+${KEEP_DAYS}" -print -delete
