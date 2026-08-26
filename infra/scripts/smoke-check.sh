#!/usr/bin/env bash
set -euo pipefail

API_BASE_URL="${API_BASE_URL:-http://localhost:8000}"
COMPOSE_FILE="${COMPOSE_FILE:-infra/docker-compose.yml}"
retries="${SMOKE_CHECK_RETRIES:-30}"
interval_seconds="${SMOKE_CHECK_INTERVAL_SECONDS:-2}"
ready_url="${API_BASE_URL}/health/ready"
curl_args=(--location --fail --silent --show-error --output /dev/null --write-out '%{http_code}')
if [[ -n "${API_HOST_HEADER:-}" ]]; then
  curl_args+=(--header "Host: ${API_HOST_HEADER}")
fi

check_ready() {
  local status
  status="$(curl "${curl_args[@]}" "${ready_url}")"
  [[ "${status}" == "200" ]]
}

for ((attempt = 1; attempt <= retries; attempt++)); do
  if check_ready; then
    exit 0
  fi

  sleep "${interval_seconds}"
done

echo "API readiness check failed after ${retries} attempts: ${ready_url}" >&2
echo "Last readiness response:" >&2
curl "${curl_args[@]}" "${ready_url}" >&2 || true
echo >&2

if command -v docker >/dev/null 2>&1; then
  echo "Docker Compose service state:" >&2
  docker compose -f "${COMPOSE_FILE}" ps >&2 || true
fi

exit 1
