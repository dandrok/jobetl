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

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

BRANCH="${DEPLOY_BRANCH:-master}"
LOG_FILE="$REPO_DIR/logs/deploy.log"
LOCK_FILE="$REPO_DIR/.deploy.lock"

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
LOCAL_REV="$(git rev-parse HEAD)"
REMOTE_REV="$(git rev-parse "origin/${BRANCH}")"

if [ "$LOCAL_REV" = "$REMOTE_REV" ]; then
    exit 0
fi

COMMITS_AHEAD="$(git rev-list --count "${LOCAL_REV}..${REMOTE_REV}")"
log "deploying ${LOCAL_REV:0:7} -> ${REMOTE_REV:0:7} (${COMMITS_AHEAD} commit(s))"

LOCK_FILE_CHANGED=false
if ! git diff --quiet "$LOCAL_REV" "$REMOTE_REV" -- package-lock.json; then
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
# `reload` is a no-op for fork mode but works for cluster mode; fall back to
# `start` on a cold host. Trailing `|| true` is deliberately absent: a failed
# reload must surface through the ERR trap.
npx pm2 reload ecosystem.config.cjs --env production || npx pm2 start ecosystem.config.cjs --env production

log "deployed $(git rev-parse --short HEAD): $(git log -1 --pretty=%s)"
