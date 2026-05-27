#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${IMAGE_TAG:-}" ]]; then
  echo "IMAGE_TAG is required" >&2
  exit 1
fi

if [[ -z "${IMAGE_PREFIX:-}" ]]; then
  echo "IMAGE_PREFIX is required, for example ghcr.io/owner/repo" >&2
  exit 1
fi

export API_IMAGE="${IMAGE_PREFIX}/api:${IMAGE_TAG}"
export WORKER_IMAGE="${IMAGE_PREFIX}/worker:${IMAGE_TAG}"
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-stakes}"
export POSTGRES_BACKUP_DIR="${POSTGRES_BACKUP_DIR:-/var/backups/stakes/postgres}"
export DOPPLER_PROJECT="${DOPPLER_PROJECT:-stakes}"
export DOPPLER_CONFIG="${DOPPLER_CONFIG:-prd}"

run_with_env() {
  if command -v doppler >/dev/null 2>&1; then
    doppler run --project "${DOPPLER_PROJECT}" --config "${DOPPLER_CONFIG}" -- "$@"
  elif [[ "${REQUIRE_DOPPLER:-false}" == "true" ]]; then
    echo "doppler CLI is required when REQUIRE_DOPPLER=true" >&2
    exit 1
  else
    "$@"
  fi
}

compose() {
  run_with_env docker compose -f infra/docker-compose.yml "$@"
}

if ! command -v doppler >/dev/null 2>&1; then
  echo "doppler CLI not found; falling back to current process environment" >&2
fi

compose pull api worker
compose up -d postgres redis
run_with_env bash ./infra/scripts/backup-postgres.sh
compose run --rm --no-deps api alembic upgrade head
compose up -d api worker
API_BASE_URL="${API_BASE_URL:-http://localhost:8000}" bash ./infra/scripts/smoke-check.sh
docker builder prune -af || true
docker image prune -af || true
docker system df || true
