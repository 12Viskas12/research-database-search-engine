#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="${REPO_DIR:-/home/justin/sub_admins/research-database-search-engine}"
BRANCH="${DEPLOY_BRANCH:-main}"
SERVICES="${DEPLOY_SERVICES:-app worker}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8000/health}"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-60}"
LOCK_FILE="${LOCK_FILE:-/tmp/research-db-deploy.lock}"

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "[deploy] Another deploy is already running, skipping."
  exit 0
fi

cd "$REPO_DIR"

current_branch="$(git rev-parse --abbrev-ref HEAD)"
if [ "$current_branch" != "$BRANCH" ]; then
  echo "[deploy] Current branch is '$current_branch', expected '$BRANCH'. Aborting."
  exit 1
fi

git fetch --quiet origin "$BRANCH"
LOCAL_SHA="$(git rev-parse HEAD)"
REMOTE_SHA="$(git rev-parse "origin/$BRANCH")"

if [ "$LOCAL_SHA" = "$REMOTE_SHA" ]; then
  exit 0
fi

echo "[deploy] New commit detected: $LOCAL_SHA -> $REMOTE_SHA"

check_health() {
  local elapsed=0
  while [ "$elapsed" -lt "$HEALTH_TIMEOUT" ]; do
    if curl -fsS --max-time 4 "$HEALTH_URL" >/dev/null 2>&1; then
      return 0
    fi
    sleep 3
    elapsed=$((elapsed + 3))
  done
  return 1
}

rollback() {
  echo "[deploy] ERROR: Deployment failed. Rolling back to $LOCAL_SHA..." >&2
  git reset --keep "$LOCAL_SHA"
  docker compose build $SERVICES
  docker compose up -d --no-deps $SERVICES
  if check_health; then
    echo "[deploy] Rollback to $LOCAL_SHA succeeded and service is healthy." >&2
  else
    echo "[deploy] CRITICAL: Rollback healthcheck also failed!" >&2
  fi
  exit 1
}

if ! git merge --ff-only "origin/$BRANCH"; then
  echo "[deploy] ERROR: Fast-forward merge failed (diverged branch or conflicting local changes)." >&2
  exit 1
fi

if ! docker compose build $SERVICES; then
  echo "[deploy] ERROR: docker compose build failed; keeping running containers." >&2
  git reset --keep "$LOCAL_SHA"
  exit 1
fi

if ! docker compose up -d --no-deps $SERVICES; then
  rollback
fi

if ! check_health; then
  rollback
fi

echo "[deploy] Successfully deployed $REMOTE_SHA ($SERVICES)."
