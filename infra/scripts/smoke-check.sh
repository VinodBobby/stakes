#!/usr/bin/env bash
set -euo pipefail

API_BASE_URL="${API_BASE_URL:-http://localhost:8000}"
retries="${SMOKE_CHECK_RETRIES:-30}"
interval_seconds="${SMOKE_CHECK_INTERVAL_SECONDS:-2}"

for ((attempt = 1; attempt <= retries; attempt++)); do
  if curl --fail --silent --show-error "${API_BASE_URL}/health"; then
    exit 0
  fi

  sleep "${interval_seconds}"
done

exit 1
