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
export REDIS_BACKUP_DIR="${REDIS_BACKUP_DIR:-/var/backups/stakes/redis}"
export DOPPLER_PROJECT="${DOPPLER_PROJECT:-stakes}"
export DOPPLER_CONFIG="${DOPPLER_CONFIG:-prd}"
export DEPLOY_SERVICES="${DEPLOY_SERVICES:-api worker}"
export STAKES_ENVIRONMENT="${STAKES_ENVIRONMENT:-production}"

compose_files=(
  -f
  infra/docker-compose.yml
  -f
  infra/docker-compose.production.yml
)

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
  run_with_env docker compose "${compose_files[@]}" "$@"
}

deploy_api=false
deploy_worker=false
for service in ${DEPLOY_SERVICES}; do
  case "${service}" in
    api)
      deploy_api=true
      ;;
    worker)
      deploy_worker=true
      ;;
    *)
      echo "Unsupported deploy service: ${service}" >&2
      exit 1
      ;;
  esac
done

if [[ "${deploy_api}" != "true" && "${deploy_worker}" != "true" ]]; then
  echo "DEPLOY_SERVICES must include api, worker, or both" >&2
  exit 1
fi

if ! command -v doppler >/dev/null 2>&1; then
  echo "doppler CLI not found; falling back to current process environment" >&2
fi

# Both services restart after the migration, so pull the complete immutable
# image pair before stopping either service. CI publishes both images for every
# server release, including API-only and worker-only changes.
compose pull api worker
compose up -d --wait postgres redis
compose stop api worker
export BACKUP_TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
run_with_env bash ./infra/scripts/backup-postgres.sh
run_with_env bash ./infra/scripts/backup-redis.sh
if [[ "${MIGRATION_COMPATIBILITY_CHECK:-true}" == "true" ]]; then
  migration_heads="$(compose run --rm --no-deps api alembic heads)"
  head_count="$(grep -cE '\(head\)$' <<<"${migration_heads}" || true)"
  if [[ "${head_count}" -ne 1 ]]; then
    echo "Expected exactly one Alembic migration head; found ${head_count}." >&2
    exit 1
  fi
  compose run --rm --no-deps api alembic history >/dev/null
fi
compose run --rm --no-deps api alembic upgrade head
compose up -d --wait api worker caddy
if [[ "${deploy_api}" == "true" ]]; then
  API_BASE_URL="${API_BASE_URL:-http://localhost:8000}" bash ./infra/scripts/smoke-check.sh
fi
docker builder prune --filter "until=${DOCKER_BUILDER_PRUNE_UNTIL:-168h}" -af || true
docker image prune -af \
  --filter "label=org.opencontainers.image.source=https://github.com/VinodBobby/stakes" \
  || true
docker system df || true
