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
export DOCKER_BUILDER="${DOCKER_BUILDER:-stakes-deploy-builder}"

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

resolve_and_verify_image() {
  local service="$1"
  local image_ref="${IMAGE_PREFIX}/${service}:${IMAGE_TAG}"
  local digest_var
  local image_var
  case "${service}" in
    api)
      digest_var=API_IMAGE_DIGEST
      image_var=API_IMAGE
      ;;
    worker)
      digest_var=WORKER_IMAGE_DIGEST
      image_var=WORKER_IMAGE
      ;;
    *)
      echo "Unsupported image service: ${service}" >&2
      return 1
      ;;
  esac
  local digest="${!digest_var:-}"

  if [[ -z "${digest}" ]]; then
    digest="$(docker buildx imagetools inspect "${image_ref}" \
      | awk '/Digest:/ { print $2; exit }')"
  fi
  if [[ ! "${digest}" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    echo "${service} image must resolve to an immutable sha256 digest" >&2
    return 1
  fi

  if [[ "${VERIFY_IMAGE_SIGNATURES}" == "true" ]]; then
    if ! command -v cosign >/dev/null 2>&1; then
      echo "cosign is required to verify production images" >&2
      return 1
    fi
    cosign verify \
      --certificate-oidc-issuer "${COSIGN_CERTIFICATE_OIDC_ISSUER}" \
      --certificate-identity-regexp "${COSIGN_CERTIFICATE_IDENTITY_REGEXP}" \
      "${image_ref}@${digest}" >/dev/null
  fi

  printf -v "${image_var}" '%s@%s' "${IMAGE_PREFIX}/${service}" "${digest}"
  export "${image_var}"
}

deployment_failure() {
  local status=$?
  trap - ERR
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

resolve_and_verify_image api
resolve_and_verify_image worker
# Both services restart after the migration, so pull the complete verified image
# pair before stopping either service. CI publishes both images for every server
# release, including API-only and worker-only changes.
compose pull api worker
compose up -d --wait postgres redis
compose stop --timeout "${DRAIN_TIMEOUT_SECONDS}" caddy api worker
export BACKUP_TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
run_with_env bash ./infra/scripts/backup-postgres.sh
run_with_env bash ./infra/scripts/backup-redis.sh
: "${DOCKER_DATABASE_MIGRATION_URL:?DOCKER_DATABASE_MIGRATION_URL is required for production migrations}"
migration_env=(-e "DATABASE_MIGRATION_URL=${DOCKER_DATABASE_MIGRATION_URL}")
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
compose up -d --wait caddy
if [[ "${deploy_api}" == "true" ]]; then
  API_BASE_URL="${API_BASE_URL:-http://localhost}" \
    API_HOST_HEADER="${API_HOST_HEADER:-api.stakes.internal-domain.com}" \
    bash ./infra/scripts/smoke-check.sh
fi
docker buildx prune --builder "${DOCKER_BUILDER}" \
  --filter "until=${DOCKER_BUILDER_PRUNE_UNTIL:-168h}" -af || true
docker image prune -af \
  --filter "label=org.opencontainers.image.source=https://github.com/VinodBobby/stakes" \
  || true
docker system df || true
