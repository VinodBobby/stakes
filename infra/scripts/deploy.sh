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

if command -v doppler >/dev/null 2>&1; then
  doppler run -- docker compose -f infra/docker-compose.yml pull api worker
  doppler run -- docker compose -f infra/docker-compose.yml up -d postgres redis api worker
else
  echo "doppler CLI not found; falling back to current process environment" >&2
  docker compose -f infra/docker-compose.yml pull api worker
  docker compose -f infra/docker-compose.yml up -d postgres redis api worker
fi

docker image prune -f
