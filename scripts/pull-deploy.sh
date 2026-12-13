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
#     source underneath a running pipeline run.
#   - `npm ci` only when package-lock.json changed between the two commits; a
#     full reinstall on a 1 GB e2-micro is minutes of CPU you don't need.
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

mkdir -p "$REPO_DIR/logs"

log() {
    printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$LOG_FILE"
}

on_error() {
    local code=$?
    # LINENO inside a trap reports the trap's own line, so use the caller frame.
    local line="${BASH_LINENO[0]}"
    log "FAILED (exit ${code}) at line ${line}; tree is at $(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
    log "pm2 was NOT reloaded, so the previous process is still serving. Inspect, then re-run."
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
LAST_GOOD="$(cat "$STATE_FILE" 2>/dev/null || true)"
if [ "$REMOTE_REV" = "$LAST_GOOD" ]; then
    exit 0
fi

BASE_REV="${LAST_GOOD:-$(git rev-parse HEAD)}"
COMMITS_AHEAD="$(git rev-list --count "${BASE_REV}..${REMOTE_REV}" 2>/dev/null || echo '?')"
log "deploying ${BASE_REV:0:7} -> ${REMOTE_REV:0:7} (${COMMITS_AHEAD} commit(s))"

# Decide before resetting: after a mid-run failure the lockfile change may have
# been committed to the tree but never installed. On the very first run there is
# no state file, so HEAD cannot be trusted as a baseline — install unconditionally.
if [ -z "$LAST_GOOD" ]; then
    LOCK_FILE_CHANGED=true
elif git diff --quiet "$BASE_REV" "$REMOTE_REV" -- package-lock.json 2>/dev/null; then
    LOCK_FILE_CHANGED=false
else
    LOCK_FILE_CHANGED=true
fi

git reset --hard "$REMOTE_REV"

if [ "$LOCK_FILE_CHANGED" = true ] || [ ! -d node_modules ]; then
    log "package-lock.json changed (or node_modules missing): npm ci"
    npm ci --no-audit --no-fund
else
    log "package-lock.json unchanged: skipping npm ci"
fi

log "running migrations"
npm run db:migrate

log "building backend and UI"
npm run build
npm run build:ui

log "reloading pm2"
# startOrReload is the idempotent form: it starts an app that is not running and
# reloads one that is, and its exit status reports failure. A `reload || start`
# chain would report success whenever `start` succeeded, letting a broken reload
# be recorded as a good deploy.
npx pm2 startOrReload ecosystem.config.cjs --env production

# Only now is the revision "good": pm2 is running the new bundle and the PM2
# process list has been saved, so a reboot restores this version.
npx pm2 save --force >/dev/null 2>&1 || true
printf '%s\n' "$REMOTE_REV" > "$STATE_FILE"

log "deployed $(git rev-parse --short HEAD): $(git log -1 --pretty=%s)"
