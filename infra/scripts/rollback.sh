#!/usr/bin/env bash
set -euo pipefail
set -E

doppler_context_loaded=false
if [[ "${1:-}" == "--_stakes-doppler-context" ]]; then
  doppler_context_loaded=true
  shift
elif command -v doppler >/dev/null 2>&1; then
  exec doppler run \
    --project "${DOPPLER_PROJECT:-stakes}" \
    --config "${DOPPLER_CONFIG:-prd}" \
    -- "$0" --_stakes-doppler-context "$@"
fi

if [[ $# -ne 2 ]]; then
  echo "Usage: ROLLBACK_CONFIRM=ROLLBACK IMAGE_TAG=<old-sha> IMAGE_PREFIX=<registry> $0 /path/to/pre-migration-backup.dump /path/to/pre-migration-redis.rdb" >&2
  exit 1
fi

if [[ -z "${IMAGE_TAG:-}" ]]; then
  echo "IMAGE_TAG is required for the known-good image pair" >&2
  exit 1
fi

if [[ -z "${IMAGE_PREFIX:-}" ]]; then
  echo "IMAGE_PREFIX is required, for example ghcr.io/owner/repo" >&2
  exit 1
fi

if [[ "${ROLLBACK_CONFIRM:-}" != "ROLLBACK" ]]; then
  echo "Set ROLLBACK_CONFIRM=ROLLBACK to restore the database backup and roll back" >&2
  exit 1
fi

backup_file="$1"
redis_backup_file="$2"
if [[ ! -f "${backup_file}" ]]; then
  echo "Backup file not found: ${backup_file}" >&2
  exit 1
fi
if [[ ! -f "${redis_backup_file}" ]]; then
  echo "Redis backup file not found: ${redis_backup_file}" >&2
  exit 1
fi

backup_name="$(basename "${backup_file}")"
redis_backup_name="$(basename "${redis_backup_file}")"
if [[ ! "${backup_name}" =~ ^stakes_([0-9]{8}T[0-9]{6}Z)\.dump$ ]]; then
  echo "Postgres backup filename must match stakes_YYYYMMDDTHHMMSSZ.dump" >&2
  exit 1
fi
postgres_backup_stamp="${BASH_REMATCH[1]}"
if [[ ! "${redis_backup_name}" =~ ^stakes_([0-9]{8}T[0-9]{6}Z)\.rdb$ ]]; then
  echo "Redis backup filename must match stakes_YYYYMMDDTHHMMSSZ.rdb" >&2
  exit 1
fi
redis_backup_stamp="${BASH_REMATCH[1]}"
if [[ "${postgres_backup_stamp}" != "${redis_backup_stamp}" ]]; then
  echo "Postgres and Redis backup timestamps must match" >&2
  exit 1
fi

export API_IMAGE="${IMAGE_PREFIX}/api:${IMAGE_TAG}"
export WORKER_IMAGE="${IMAGE_PREFIX}/worker:${IMAGE_TAG}"
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-stakes}"
export DOPPLER_PROJECT="${DOPPLER_PROJECT:-stakes}"
export DOPPLER_CONFIG="${DOPPLER_CONFIG:-prd}"
export POSTGRES_RESTORE_CONFIRM=RESTORE
export DRAIN_TIMEOUT_SECONDS="${DRAIN_TIMEOUT_SECONDS:-30}"
export VERIFY_IMAGE_SIGNATURES="${VERIFY_IMAGE_SIGNATURES:-true}"
export COSIGN_CERTIFICATE_OIDC_ISSUER="${COSIGN_CERTIFICATE_OIDC_ISSUER:-https://token.actions.githubusercontent.com}"
export COSIGN_CERTIFICATE_IDENTITY_REGEXP="${COSIGN_CERTIFICATE_IDENTITY_REGEXP:-^https://github.com/VinodBobby/stakes/.github/workflows/ci.yml@refs/heads/main$}"

source "$(dirname "${BASH_SOURCE[0]}")/verify-images.sh"
source "$(dirname "${BASH_SOURCE[0]}")/validate-database-url-roles.sh"

compose_files=(
  -f
  infra/docker-compose.yml
  -f
  infra/docker-compose.production.yml
)

run_with_env() {
  if [[ "${doppler_context_loaded}" == "true" ]]; then
    "$@"
  elif command -v doppler >/dev/null 2>&1; then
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

redis_restored=false
postgres_restored=false
traffic_promoted=false
rollback_failure() {
  local status=$?
  trap - ERR
  if [[ "${traffic_promoted}" == "true" ]]; then
    compose stop --timeout "${DRAIN_TIMEOUT_SECONDS}" caddy || true
  fi
  echo "Rollback failed (redis_restored=${redis_restored}, postgres_restored=${postgres_restored}); traffic remains drained." >&2
  compose ps >&2 || true
  return "${status}"
}
trap rollback_failure ERR

verify_images
validate_database_url_roles

# Validate both artifacts before stopping services or modifying either data
# store. A filename and matching timestamp are not enough to prove integrity.
compose run --rm --no-deps -T --entrypoint pg_restore postgres --list \
  < "${backup_file}" > /dev/null
redis_backup_dir="$(cd "$(dirname "${redis_backup_file}")" && pwd)"
redis_backup_name="$(basename "${redis_backup_file}")"
compose run --rm --no-deps -T --entrypoint redis-check-rdb \
  -v "${redis_backup_dir}:/backup:ro" redis "/backup/${redis_backup_name}" \
  > /dev/null

# Pull the old pair before stopping services. Restore the exact pre-migration
# schema, data, and Redis queue state; do not run an Alembic downgrade against
# account-scoped rows.
compose pull api worker
compose stop --timeout "${DRAIN_TIMEOUT_SECONDS:-30}" api worker redis caddy
compose up -d --wait postgres
run_with_env bash ./infra/scripts/restore-redis.sh "${redis_backup_file}"
redis_restored=true
compose up -d --wait redis
run_with_env bash ./infra/scripts/restore-postgres.sh "${backup_file}"
postgres_restored=true
compose exec -T postgres /usr/local/bin/provision-production.sh
traffic_promoted=true
compose up -d --wait api worker caddy

API_BASE_URL="${API_BASE_URL:-http://localhost}" \
  API_HOST_HEADER="${API_HOST_HEADER:-api.stakes.internal-domain.com}" \
  bash ./infra/scripts/smoke-check.sh
