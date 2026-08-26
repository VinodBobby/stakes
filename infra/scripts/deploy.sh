#!/usr/bin/env bash
set -euo pipefail
set -E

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
export VERIFY_IMAGE_SIGNATURES="${VERIFY_IMAGE_SIGNATURES:-true}"
export COSIGN_CERTIFICATE_OIDC_ISSUER="${COSIGN_CERTIFICATE_OIDC_ISSUER:-https://token.actions.githubusercontent.com}"
export COSIGN_CERTIFICATE_IDENTITY_REGEXP="${COSIGN_CERTIFICATE_IDENTITY_REGEXP:-^https://github.com/VinodBobby/stakes/.github/workflows/ci.yml@refs/heads/main$}"
export DRAIN_TIMEOUT_SECONDS="${DRAIN_TIMEOUT_SECONDS:-30}"
export DOCKER_BUILDER="${DOCKER_BUILDER:-stakes-deploy-builder-${GITHUB_RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)-$$}}"

if [[ "${DOCKER_BUILDER}" != stakes-deploy-builder-* ]]; then
  echo "DOCKER_BUILDER must use the stakes-deploy-builder-* repository prefix" >&2
  exit 1
fi
if [[ "${STAKES_ENVIRONMENT}" == "production" && "${MIGRATION_COMPATIBILITY_CHECK:-true}" != "true" ]]; then
  echo "MIGRATION_COMPATIBILITY_CHECK must be true in production" >&2
  exit 1
fi

source "$(dirname "${BASH_SOURCE[0]}")/verify-images.sh"

database_url_user() {
  local url="$1"
  local authority="${url#*://}"
  if [[ "${authority}" == "${url}" || "${authority}" != *@* ]]; then
    echo "Database URL must include a user and host" >&2
    return 1
  fi
  authority="${authority%@*}"
  printf '%s' "${authority%%:*}"
}

validate_database_url_roles() {
  : "${POSTGRES_APP_USER:?POSTGRES_APP_USER is required in production}"
  : "${POSTGRES_MIGRATION_USER:?POSTGRES_MIGRATION_USER is required in production}"
  : "${DOCKER_DATABASE_URL:?DOCKER_DATABASE_URL is required in production}"
  : "${DOCKER_DATABASE_MIGRATION_URL:?DOCKER_DATABASE_MIGRATION_URL is required for production migrations}"
  local runtime_user
  local migration_user
  runtime_user="$(database_url_user "${DOCKER_DATABASE_URL}")"
  migration_user="$(database_url_user "${DOCKER_DATABASE_MIGRATION_URL}")"
  if [[ "${runtime_user}" != "${POSTGRES_APP_USER}" ]]; then
    echo "DOCKER_DATABASE_URL must use POSTGRES_APP_USER" >&2
    return 1
  fi
  if [[ "${migration_user}" != "${POSTGRES_MIGRATION_USER}" ]]; then
    echo "DOCKER_DATABASE_MIGRATION_URL must use POSTGRES_MIGRATION_USER" >&2
    return 1
  fi
}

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

builder_ready=false
builder_created=false
traffic_promoted=false
prepare_builder() {
  if docker buildx inspect "${DOCKER_BUILDER}" >/dev/null 2>&1; then
    docker buildx use "${DOCKER_BUILDER}"
  else
    docker buildx create --name "${DOCKER_BUILDER}" --driver docker-container --use
    builder_created=true
  fi
  builder_ready=true
}

cleanup_builder() {
  if [[ "${builder_ready}" != "true" ]]; then
    return 0
  fi
  local cleanup_status=0
  local remove_status=0
  docker buildx prune --builder "${DOCKER_BUILDER}" \
    --filter "until=${DOCKER_BUILDER_PRUNE_UNTIL:-168h}" -af || cleanup_status=$?
  if [[ "${builder_created}" == "true" ]]; then
    docker buildx rm "${DOCKER_BUILDER}" || remove_status=$?
  fi
  builder_ready=false
  if [[ "${cleanup_status}" -eq 0 ]]; then
    cleanup_status="${remove_status}"
  fi
  return "${cleanup_status}"
}

deployment_failure() {
  local status=$?
  trap - ERR
  if [[ "${traffic_promoted}" == "true" ]]; then
    compose stop --timeout "${DRAIN_TIMEOUT_SECONDS}" caddy || true
  fi
  if cleanup_builder; then
    :
  else
    local cleanup_status=$?
    echo "Builder cleanup failed for ${DOCKER_BUILDER} (status ${cleanup_status})" >&2
  fi
  echo "Deployment failed; leaving application traffic drained for recovery." >&2
  compose ps >&2 || true
  return "${status}"
}
trap deployment_failure ERR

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

validate_database_url_roles
prepare_builder
verify_images
# Both services restart after the migration, so pull the complete verified image
# pair before stopping either service. CI publishes both images for every server
# release, including API-only and worker-only changes.
compose pull api worker
compose up -d --wait postgres redis
compose exec -T postgres /usr/local/bin/provision-production.sh
compose stop --timeout "${DRAIN_TIMEOUT_SECONDS}" caddy api worker
export BACKUP_TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
run_with_env bash ./infra/scripts/backup-postgres.sh
run_with_env bash ./infra/scripts/backup-redis.sh
: "${DOCKER_DATABASE_MIGRATION_URL:?DOCKER_DATABASE_MIGRATION_URL is required for production migrations}"
migration_env_file="$(mktemp)"
chmod 600 "${migration_env_file}"
printf 'DATABASE_MIGRATION_URL=%s\n' "${DOCKER_DATABASE_MIGRATION_URL}" > "${migration_env_file}"
cleanup_migration_env() {
  rm -f "${migration_env_file}"
}
trap cleanup_migration_env EXIT
migration_env=(--env-file "${migration_env_file}")
if [[ "${MIGRATION_COMPATIBILITY_CHECK:-true}" == "true" ]]; then
  migration_heads="$(compose run --rm --no-deps "${migration_env[@]}" api alembic heads)"
  head_count="$(grep -cE '\(head\)$' <<<"${migration_heads}" || true)"
  if [[ "${head_count}" -ne 1 ]]; then
    echo "Expected exactly one Alembic migration head; found ${head_count}." >&2
    exit 1
  fi
  compose run --rm --no-deps "${migration_env[@]}" api alembic history >/dev/null
fi
compose run --rm --no-deps "${migration_env[@]}" api alembic upgrade head
# Start the new application pair without edge traffic. This is the canary
# promotion gate: both containers and the queue must pass health checks before
# Caddy receives traffic.
compose up -d --wait api worker
compose exec -T api python -c \
  "import urllib.request; urllib.request.urlopen('http://localhost:8000/health/ready', timeout=5).read()"
compose exec -T worker python -m app.main --healthcheck
compose exec -T redis redis-cli ping
traffic_promoted=true
compose up -d --wait caddy
if [[ "${deploy_api}" == "true" ]]; then
  API_BASE_URL="${API_BASE_URL:-http://localhost}" \
    API_HOST_HEADER="${API_HOST_HEADER:-api.stakes.internal-domain.com}" \
    bash ./infra/scripts/smoke-check.sh
fi
if cleanup_builder; then
  :
else
  cleanup_status=$?
  echo "Builder cleanup failed for ${DOCKER_BUILDER} (status ${cleanup_status})" >&2
  exit "${cleanup_status}"
fi
docker image prune -af \
  --filter "label=org.opencontainers.image.source=https://github.com/VinodBobby/stakes" \
  || true
docker system df || true
