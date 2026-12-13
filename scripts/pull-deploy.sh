#!/usr/bin/env bash
#
# Pull-based deploy for hosts that GitHub Actions cannot reach.
#
# GitHub-hosted runners have no IPv6 egress (actions/runner-images#668), so an
# IPv6-only VM cannot accept `appleboy/ssh-action`. Instead the VM pulls:
# this script is run from cron, does nothing unless there is something new to
# deploy, and then rebuilds and reloads the API.
#
# Design notes:
#   - One lock, shared with the scrape cron, so `git reset --hard` never swaps
#     source underneath a running pipeline run. The fd is closed before pm2 so a
#     long-lived daemon cannot inherit and hold it.
#   - Revisions are tracked by what actually succeeded: `.deploy-state` holds the
#     last deployed revision, `.deps-state` the installed lockfile hash.
#   - `dist/`, `ui/dist/` and `node_modules/` are rolled back together. A bundle
#     from revision A running against dependencies from B is how you get an
#     unattended cron that dies at import.
#   - Builds happen on the host because Actions cannot ship an artifact here.
#     That needs swap: see deployment.md.
#
# Usage:  scripts/pull-deploy.sh
# Cron:   */5 * * * * /home/ubuntu/jobetl/scripts/pull-deploy.sh >> /home/ubuntu/jobetl/logs/cron-deploy.log 2>&1

set -euo pipefail

# Bash re-reads a script from its file offset as it executes, so a
# `git reset --hard` that replaces this file mid-run can make bash execute
# garbage. Re-exec from a private copy before touching the working tree, and
# carry the repo path across because BASH_SOURCE then points at the copy.
if [ "${JOBETL_PULL_DEPLOY_REEXEC:-}" != "1" ]; then
    REPO_DIR_FROM_SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    private_copy="$(mktemp /tmp/jobetl-pull-deploy.XXXXXX.sh)"
    # If exec fails, control returns here (and set -e exits); clean up in that
    # case so a failed hand-off cannot leave a stray copy in /tmp.
    trap 'rm -f "$private_copy"' EXIT
    cp "${BASH_SOURCE[0]}" "$private_copy"
    chmod +x "$private_copy"
    JOBETL_PULL_DEPLOY_REEXEC=1 JOBETL_REPO_DIR="$REPO_DIR_FROM_SOURCE" \
        exec "$private_copy" "$@"
fi

# The child inherits the copy as an open file: unlinking it now keeps it
# readable for the life of this process while leaving nothing in /tmp. Only do
# this for a path this script created, never for the checkout's own copy.
case "${BASH_SOURCE[0]}" in
    /tmp/jobetl-pull-deploy.*) rm -f "${BASH_SOURCE[0]}" 2>/dev/null || true ;;
esac

REPO_DIR="${JOBETL_REPO_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$REPO_DIR"

BRANCH="${DEPLOY_BRANCH:-master}"
LOG_FILE="$REPO_DIR/logs/deploy.log"
LOCK_FILE="$REPO_DIR/.deploy.lock"
STATE_FILE="$REPO_DIR/.deploy-state"
DEPS_FILE="$REPO_DIR/.deps-state"

mkdir -p "$REPO_DIR/logs"

log() {
    printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$LOG_FILE"
}

on_error() {
    local code=$?
    # LINENO inside a trap reports the trap's own line, so use the caller frame.
    local line="${BASH_LINENO[0]}"
    log "FAILED (exit ${code}) at line ${line}; tree is at $(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
    log "the revision was NOT recorded, so the next tick retries. Check 'pm2 status' and logs/deploy.log."
    exit "$code"
}
trap on_error ERR

# Restore the triple a running bundle depends on. Called on any failure after
# the new artifacts were produced, so a half-applied deploy cannot leave the
# cron running code A against dependencies B.
rollback_artifacts() {
    if [ -d dist.prev ]; then
        rm -rf dist
        mv dist.prev dist
    fi
    if [ -d ui/dist.prev ]; then
        rm -rf ui/dist
        mv ui/dist.prev ui/dist
    fi
    if [ -d node_modules.prev ]; then
        rm -rf node_modules
        mv node_modules.prev node_modules
        # The restored tree belongs to the previous lockfile, so forget the
        # marker: the next tick reinstalls unless the target matches again.
        rm -f "$DEPS_FILE"
    fi
}

# Wait for any in-flight scrape instead of failing the tick; a deploy that
# retries in five minutes is better than a half-applied tree.
exec 9>"$LOCK_FILE"
if ! flock -w 1800 9; then
    log "another job held the lock for 30 min; skipping this tick"
    exit 0
fi

git fetch --quiet origin "$BRANCH"
REMOTE_REV="$(git rev-parse "origin/${BRANCH}")"
WANT_LOCK="$(git rev-parse "${REMOTE_REV}:package-lock.json" 2>/dev/null || echo none)"

# Compare against the last *successfully deployed* revision, not HEAD. After a
# failed build HEAD already equals origin/master, so keying off HEAD would make
# every later tick — and the manual re-run the error handler asks for — exit
# immediately and never retry the broken deploy.
#
# HEAD is checked too, so a rollback of origin/master to the last good revision
# still repairs a tree left at the bad one. Dependency state is checked as well:
# an interrupted install can leave all three revisions equal while node_modules
# is half-written, and the fast path would then hide it forever.
LAST_GOOD="$(cat "$STATE_FILE" 2>/dev/null || true)"
CURRENT_REV="$(git rev-parse HEAD)"
INSTALLED_LOCK="$(cat "$DEPS_FILE" 2>/dev/null || true)"

deps_ready=false
if [ -d node_modules ] && [ "$INSTALLED_LOCK" = "$WANT_LOCK" ]; then
    deps_ready=true
fi

if [ "$REMOTE_REV" = "$LAST_GOOD" ] && [ "$CURRENT_REV" = "$LAST_GOOD" ] && [ "$deps_ready" = true ]; then
    exit 0
fi

BASE_REV="${LAST_GOOD:-$CURRENT_REV}"
COMMITS_AHEAD="$(git rev-list --count "${BASE_REV}..${REMOTE_REV}" 2>/dev/null || echo '?')"
log "deploying ${BASE_REV:0:7} -> ${REMOTE_REV:0:7} (${COMMITS_AHEAD} commit(s))"

git reset --hard "$REMOTE_REV"

if [ "$WANT_LOCK" != "$INSTALLED_LOCK" ] || [ ! -d node_modules ]; then
    # Create the recovery copy only when there is not one already: a previous
    # attempt may have been interrupted, and its copy is the only complete tree.
    if [ ! -d node_modules.prev ] && [ -d node_modules ]; then
        cp -a node_modules node_modules.prev
    fi
    # Clear the marker before installing so an interruption forces a reinstall.
    rm -f "$DEPS_FILE"
    log "dependencies out of date (lock ${INSTALLED_LOCK:0:7} -> ${WANT_LOCK:0:7}): npm ci"
    if ! npm ci --no-audit --no-fund; then
        log "npm ci failed; restoring the previous node_modules"
        rollback_artifacts
        exit 1
    fi
    printf '%s\n' "$WANT_LOCK" > "$DEPS_FILE"
else
    log "dependencies already match ${WANT_LOCK:0:7}: skipping npm ci"
fi

log "running migrations"
npm run db:migrate

# tsup --clean and vite build both empty their output directory before compiling,
# so a failed build would leave the host with no bundle at all — and the scrape
# cron would then fail until the next successful deploy.
log "building backend and UI"
rm -rf dist.prev ui/dist.prev
[ -d dist ] && cp -a dist dist.prev
[ -d ui/dist ] && cp -a ui/dist ui/dist.prev

if ! npm run build; then
    log "backend build failed; rolling back bundle and dependencies"
    rollback_artifacts
    exit 1
fi

if ! npm run build:ui; then
    log "UI build failed; rolling back bundle and dependencies"
    rollback_artifacts
    exit 1
fi

log "reloading pm2"
# startOrReload is the idempotent form: it starts an app that is not running and
# reloads one that is. Its exit status only covers the spawn, though, so a crash
# on startup is checked separately below.
#
# 9>&- is load-bearing: `pm2` starts a long-lived daemon, which inherits open
# descriptors. Without closing the lock fd here, the daemon holds the deploy lock
# forever and every later deploy *and* every scrape blocks on flock and skips.
npx pm2 startOrReload ecosystem.config.cjs --env production 9>&-

# Readiness gate. Without it a process that dies on startup (EADDRINUSE, a bad
# import, missing env) would still be recorded as a good deploy and never
# retried.
#
# Two conditions, because neither alone is enough: pm2 must report the app
# online, and the port must answer. The port probe alone can be satisfied by a
# stale process that still holds 3001 while the *new* one died with EADDRINUSE.
API_PROBE_URL="${API_PROBE_URL:-http://127.0.0.1:3001/api/jobs}"
log "waiting for the API to accept connections"
api_up=false
for _ in $(seq 1 20); do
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
        200|401|403)
            if [ "$status" = "online" ]; then
                api_up=true
                break
            fi
            ;;
    esac
    sleep 1
done

if [ "$api_up" != true ]; then
    log "the API did not come up within 20s (pm2 status: ${status:-unknown}, last HTTP: ${code:-none}); rolling back"
    npx pm2 logs jobetl-api --lines 20 --nostream 2>/dev/null 9>&- || true
    rollback_artifacts
    # Best effort: put the previous bundle back in front of pm2 so the dashboard
    # and any scrape keep working while the next tick retries.
    npx pm2 startOrReload ecosystem.config.cjs --env production 9>&- || true
    exit 1
fi

# Only now is the revision "good": the new bundle answered on its port and the
# PM2 process list is saved, so a reboot restores this version.
rm -rf dist.prev ui/dist.prev node_modules.prev
npx pm2 save --force >/dev/null 2>&1 9>&- || true
printf '%s\n' "$REMOTE_REV" > "$STATE_FILE"

log "deployed $(git rev-parse --short HEAD): $(git log -1 --pretty=%s)"
