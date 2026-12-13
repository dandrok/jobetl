#!/usr/bin/env bash
#
# Push-deploy from your laptop to the IPv6-only host.
#
# Why this exists instead of a pull-deploy cron: the host has no public IPv4 and
# github.com has no AAAA record, so the box cannot fetch its own source, and
# GitHub-hosted runners cannot SSH to it either. Your laptop has both addresses,
# so it does the transfer.
#
# Usage:
#   cp ops/deploy-local.example.sh scripts/deploy.local.sh   # gitignored
#   chmod +x scripts/deploy.local.sh
#   JOBETL_HOST=2600:...  scripts/deploy.local.sh
#
# The remote half runs under the same flock as the scrape cron, so a rebuild can
# never swap source underneath a running pipeline run.

set -euo pipefail

HOST="${JOBETL_HOST:?set JOBETL_HOST to the VM IPv6 address}"
REMOTE_DIR="${JOBETL_DIR:-/home/ubuntu/jobetl}"
BRANCH="${DEPLOY_BRANCH:-master}"
SSH_OPTS=(-6 -o BatchMode=yes)

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# --- local preconditions -------------------------------------------------
if [ -n "$(git status --porcelain)" ]; then
    echo "working tree is dirty; commit or stash before deploying" >&2
    exit 1
fi

REV="$(git rev-parse HEAD)"
git fetch --quiet origin "$BRANCH"
if [ "$REV" != "$(git rev-parse "origin/$BRANCH")" ]; then
    echo "HEAD ($REV) is not origin/$BRANCH; push first" >&2
    exit 1
fi

echo "deploying ${REV:0:7} to $HOST:$REMOTE_DIR"

# --- transfer ------------------------------------------------------------
# No --delete: the remote keeps .env, cv.md, cv-ai.md, logs and build output.
# Build output is NOT shipped; it is compiled on the VM so it matches its libc.
rsync -az \
    --exclude '.git/' \
    --exclude 'node_modules/' \
    --exclude 'dist/' \
    --exclude 'ui/dist/' \
    --exclude '.env' \
    --exclude 'logs/' \
    --exclude '.deploy.lock' \
    --exclude '.deploy-state' \
    --exclude '.deps-state' \
    -e "ssh ${SSH_OPTS[*]}" \
    ./ "ubuntu@[$HOST]:$REMOTE_DIR/"

# --- remote build + reload ----------------------------------------------
ssh "${SSH_OPTS[@]}" "ubuntu@[$HOST]" bash -s -- "$REMOTE_DIR" "$REV" <<'REMOTE'
set -euo pipefail
REMOTE_DIR="$1"
REV="$2"
cd "$REMOTE_DIR"

exec 9>.deploy.lock
if ! flock -w 1800 9; then
    echo "another job holds the deploy lock; aborting" >&2
    exit 1
fi

# Dependencies: reinstall only when the lockfile differs from what is installed.
WANT_LOCK="$(sha256sum package-lock.json | cut -d' ' -f1)"
HAVE_LOCK="$(cat .deps-state 2>/dev/null || true)"

if [ "$WANT_LOCK" != "$HAVE_LOCK" ] || [ ! -d node_modules ]; then
    if [ ! -d node_modules.prev ] && [ -d node_modules ]; then
        cp -a node_modules node_modules.prev
    fi
    rm -f .deps-state
    echo "==> npm ci"
    if ! npm ci --no-audit --no-fund; then
        echo "npm ci failed; restoring the previous tree" >&2
        if [ -d node_modules.prev ]; then rm -rf node_modules; mv node_modules.prev node_modules; fi
        exit 1
    fi
    printf '%s\n' "$WANT_LOCK" > .deps-state
else
    echo "==> dependencies unchanged"
fi

echo "==> migrations"
npm run db:migrate

rm -rf dist.prev ui/dist.prev
[ -d dist ] && cp -a dist dist.prev
[ -d ui/dist ] && cp -a ui/dist ui/dist.prev

# Bundle and dependency tree roll back together: a bundle from revision A must
# never run against dependencies from B.
rollback() {
    if [ -d dist.prev ]; then rm -rf dist; mv dist.prev dist; fi
    if [ -d ui/dist.prev ]; then rm -rf ui/dist; mv ui/dist.prev ui/dist; fi
    if [ -d node_modules.prev ]; then rm -rf node_modules; mv node_modules.prev node_modules; rm -f .deps-state; fi
}

echo "==> build"
if ! npm run build; then
    echo "backend build failed; rolling back" >&2; rollback; exit 1
fi
if ! npm run build:ui; then
    echo "UI build failed; rolling back" >&2; rollback; exit 1
fi

echo "==> reload"
npx pm2 startOrReload ecosystem.config.cjs --env production 9>&-

# Readiness: pm2 must report online AND the port must answer. The port alone can
# be satisfied by a stale process while the new one died with EADDRINUSE.
API_PROBE_URL="${API_PROBE_URL:-http://127.0.0.1:3001/api/jobs}"
for i in $(seq 1 20); do
    status="$(npx pm2 jlist 2>/dev/null 9>&- | node -e '
        let raw = "";
        process.stdin.on("data", (c) => (raw += c)).on("end", () => {
          try {
            const app = JSON.parse(raw).find((p) => p.name === "jobetl-api");
            process.stdout.write(app ? String(app.pm2_env.status) : "missing");
          } catch {
            process.stdout.write("unknown");
          }
        });
    ' 2>/dev/null || echo unknown)"
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "$API_PROBE_URL" 2>/dev/null || true)"

    case "$code" in
        200|401|403) [ "$status" = "online" ] && break ;;
    esac

    if [ "$i" = "20" ]; then
        echo "API did not come up (pm2=$status http=$code); rolling back" >&2
        rollback
        npx pm2 startOrReload ecosystem.config.cjs --env production 9>&- || true
        exit 1
    fi
    sleep 1
done

rm -rf dist.prev ui/dist.prev node_modules.prev
npx pm2 save --force >/dev/null 2>&1 9>&- || true
printf '%s\n' "$REV" > .deploy-state
echo "deployed ${REV:0:7}"
REMOTE
