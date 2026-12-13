#!/usr/bin/env bash
#
# Pull-based deploy for hosts that GitHub Actions cannot reach.
#
# GitHub-hosted runners have no IPv6 egress (actions/runner-images#668), so an
# IPv6-only VM cannot accept `appleboy/ssh-action`. Instead the VM pulls:
# this script is run from cron, does nothing unless origin/<branch> moved, and
# then rebuilds and reloads the API.
#
# Design notes:
#   - One lock, shared with the scrape cron, so `git reset --hard` never swaps
#     source underneath a running pipeline run. The fd is closed before pm2 so a
#     long-lived daemon cannot inherit and hold it.
#   - Revisions are tracked by what actually succeeded: `.deploy-state` holds the
#     last deployed revision, `.deps-state` the installed lockfile hash. Both are
#     written only after the step they describe succeeded, so a failure retries.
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

# Wait for any in-flight scrape instead of failing the tick; a deploy that
# retries in five minutes is better than a half-applied tree.
exec 9>"$LOCK_FILE"
if ! flock -w 1800 9; then
    log "another job held the lock for 30 min; skipping this tick"
    exit 0
fi

git fetch --quiet origin "$BRANCH"
REMOTE_REV="$(git rev-parse "origin/${BRANCH}")"

# Compare against the last *successfully deployed* revision, not HEAD. After a
# failed build HEAD already equals origin/master, so keying off HEAD would make
# every later tick — and the manual re-run the error handler asks for — exit
# immediately and never retry the broken deploy.
#
# HEAD is also checked: a rollback of origin/master to the last good revision
# must still repair a tree left at the bad one.
LAST_GOOD="$(cat "$STATE_FILE" 2>/dev/null || true)"
CURRENT_REV="$(git rev-parse HEAD)"
if [ "$REMOTE_REV" = "$LAST_GOOD" ] && [ "$CURRENT_REV" = "$LAST_GOOD" ]; then
    exit 0
fi

BASE_REV="${LAST_GOOD:-$CURRENT_REV}"
COMMITS_AHEAD="$(git rev-list --count "${BASE_REV}..${REMOTE_REV}" 2>/dev/null || echo '?')"
log "deploying ${BASE_REV:0:7} -> ${REMOTE_REV:0:7} (${COMMITS_AHEAD} commit(s))"

# Decide whether to reinstall by comparing the *installed* lockfile hash with the
# target's, not by diffing two commits. npm ci wipes node_modules, so an
# interrupted install leaves a tree that no commit comparison can detect; the
# marker is removed before installing and written only after npm ci succeeds.
WANT_LOCK="$(git rev-parse "${REMOTE_REV}:package-lock.json" 2>/dev/null || echo none)"
HAVE_LOCK="$(cat "$DEPS_FILE" 2>/dev/null || true)"

git reset --hard "$REMOTE_REV"

if [ "$WANT_LOCK" != "$HAVE_LOCK" ] || [ ! -d node_modules ]; then
    # Clear the marker before installing: an interrupted npm ci then forces a
    # reinstall next tick instead of being trusted as complete.
    rm -f "$DEPS_FILE"
    log "dependencies out of date (lock ${HAVE_LOCK:0:7} -> ${WANT_LOCK:0:7}): npm ci"

    # npm ci deletes node_modules before installing. If it fails, the scrape cron
    # would have no dependency tree and every scheduled run would die at import,
    # long after this script gave up. Keep the previous tree and put it back.
    rm -rf node_modules.prev
    [ -d node_modules ] && cp -a node_modules node_modules.prev
    if ! npm ci --no-audit --no-fund; then
        log "npm ci failed; restoring the previous node_modules"
        rm -rf node_modules
        [ -d node_modules.prev ] && mv node_modules.prev node_modules
        exit 1
    fi
    rm -rf node_modules.prev
    printf '%s\n' "$WANT_LOCK" > "$DEPS_FILE"
else
    log "dependencies already match ${WANT_LOCK:0:7}: skipping npm ci"
fi

log "running migrations"
npm run db:migrate

# tsup --clean and vite build both empty their output directory before compiling,
# so a failed build would leave the host with no bundle at all — and the scrape
# cron would then fail until the next successful deploy. Keep the previous
# output and put it back if either build fails.
log "building backend and UI"
rm -rf dist.prev ui/dist.prev
[ -d dist ] && cp -a dist dist.prev
[ -d ui/dist ] && cp -a ui/dist ui/dist.prev

if ! npm run build; then
    log "backend build failed; restoring the previous dist/"
    rm -rf dist
    [ -d dist.prev ] && mv dist.prev dist
    exit 1
fi

if ! npm run build:ui; then
    log "UI build failed; restoring the previous ui/dist/"
    rm -rf ui/dist
    [ -d ui/dist.prev ] && mv ui/dist.prev ui/dist
    exit 1
fi

rm -rf dist.prev ui/dist.prev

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
    log "the API did not come up within 20s (pm2 status: ${status:-unknown}, last HTTP: ${code:-none}); not recording this revision"
    npx pm2 logs jobetl-api --lines 20 --nostream 2>/dev/null 9>&- || true
    exit 1
fi

# Only now is the revision "good": the new bundle answered on its port and the
# PM2 process list is saved, so a reboot restores this version.
npx pm2 save --force >/dev/null 2>&1 9>&- || true
printf '%s\n' "$REMOTE_REV" > "$STATE_FILE"

log "deployed $(git rev-parse --short HEAD): $(git log -1 --pretty=%s)"
