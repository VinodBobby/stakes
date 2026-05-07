#!/usr/bin/env bash
set -euo pipefail

API_BASE_URL="${API_BASE_URL:-http://localhost:8000}"
curl --fail --silent --show-error "${API_BASE_URL}/health"

