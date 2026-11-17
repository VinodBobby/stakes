#!/usr/bin/env bash

set -Eeuo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "${script_dir}/../.." && pwd)"
compose_file="${repo_root}/infra/docker-compose.integration.yml"
project_name="stakes-integration-${GITHUB_RUN_ID:-local-$$}"
postgres_port="${STAKES_TEST_POSTGRES_PORT:-55432}"
redis_port="${STAKES_TEST_REDIS_PORT:-56379}"
database_url="postgresql://stakes:stakes@127.0.0.1:${postgres_port}/stakes"
redis_url="redis://127.0.0.1:${redis_port}/0"
python_bin="${repo_root}/.venv/bin/python"

if [[ ! -x "${python_bin}" ]]; then
  echo "${python_bin} is missing; run make setup-python first." >&2
  exit 1
fi

compose=(docker compose --project-name "${project_name}" --file "${compose_file}")

cleanup() {
  "${compose[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT

"${compose[@]}" up --detach --wait postgres redis

(
  cd "${repo_root}/apps/api"
  DATABASE_MIGRATION_URL="${database_url}" ../../.venv/bin/alembic upgrade head
  DATABASE_MIGRATION_URL="${database_url}" ../../.venv/bin/alembic downgrade base
  DATABASE_MIGRATION_URL="${database_url}" ../../.venv/bin/alembic upgrade head
)

(
  cd "${repo_root}"
  STAKES_RUN_INTEGRATION=1 \
  STAKES_TEST_DATABASE_URL="${database_url}" \
  STAKES_TEST_REDIS_URL="${redis_url}" \
  PYTHONPATH="${repo_root}/apps/api:${repo_root}/packages/execution-policy:${repo_root}/packages/market-signals:${repo_root}/packages/notifications:${repo_root}/packages/portfolio-rules:${repo_root}/packages/runtime-config" \
  "${python_bin}" -m unittest apps.api.tests.test_integration_architecture
)

(
  cd "${repo_root}"
  STAKES_RUN_INTEGRATION=1 \
  STAKES_TEST_DATABASE_URL="${database_url}" \
  PYTHONPATH="${repo_root}/apps/api:${repo_root}/packages/execution-policy:${repo_root}/packages/market-signals:${repo_root}/packages/notifications:${repo_root}/packages/portfolio-rules:${repo_root}/packages/runtime-config" \
  "${python_bin}" -m unittest apps.api.tests.test_confidence_integration
)

(
  cd "${repo_root}"
  STAKES_RUN_INTEGRATION=1 \
  STAKES_TEST_DATABASE_URL="${database_url}" \
  STAKES_ENVIRONMENT=local STAKES_AUTH_MODE=local STAKES_DEMO_MODE=true \
  STAKES_LOCAL_AUTH_TOKEN=integration-test-token \
  PYTHONPATH="${repo_root}/apps/api:${repo_root}/packages/execution-policy:${repo_root}/packages/market-signals:${repo_root}/packages/notifications:${repo_root}/packages/portfolio-rules:${repo_root}/packages/runtime-config" \
  "${python_bin}" -m unittest apps.api.tests.test_strategy_draft_integration
)

(
  cd "${repo_root}"
  STAKES_RUN_INTEGRATION=1 \
  STAKES_TEST_DATABASE_URL="${database_url}" \
  STAKES_TEST_REDIS_URL="${redis_url}" \
  PYTHONPATH="${repo_root}/apps/worker:${repo_root}/packages/execution-policy:${repo_root}/packages/market-signals:${repo_root}/packages/notifications:${repo_root}/packages/portfolio-rules:${repo_root}/packages/runtime-config" \
  "${python_bin}" -m unittest apps.worker.tests.test_integration_architecture
)

(
  cd "${repo_root}"
  STAKES_RUN_INTEGRATION=1 \
  STAKES_TEST_DATABASE_URL="${database_url}" \
  STAKES_AUTH_MODE=local \
  STAKES_ENVIRONMENT=local \
  STAKES_LOCAL_AUTH_TOKEN=integration-test-token \
  PYTHONPATH="${repo_root}/apps/api:${repo_root}/packages/execution-policy:${repo_root}/packages/market-signals:${repo_root}/packages/notifications:${repo_root}/packages/portfolio-rules:${repo_root}/packages/runtime-config" \
  "${python_bin}" -m unittest apps.api.tests.test_reposition_proposals_integration
)

(
  cd "${repo_root}"
  STAKES_RUN_INTEGRATION=1 \
  STAKES_TEST_DATABASE_URL="${database_url}" \
  PYTHONPATH="${repo_root}/apps/worker:${repo_root}/packages/execution-policy:${repo_root}/packages/market-signals:${repo_root}/packages/notifications:${repo_root}/packages/portfolio-rules:${repo_root}/packages/runtime-config" \
  "${python_bin}" -m unittest apps.worker.tests.test_holdings_review_integration
)

(
  cd "${repo_root}"
  STAKES_RUN_INTEGRATION=1 \
  STAKES_TEST_DATABASE_URL="${database_url}" \
  PYTHONPATH="${repo_root}/apps/worker:${repo_root}/packages/execution-policy:${repo_root}/packages/market-signals:${repo_root}/packages/notifications:${repo_root}/packages/portfolio-rules:${repo_root}/packages/runtime-config" \
  "${python_bin}" -m unittest apps.worker.tests.test_daily_workflow_integration
)

(
  cd "${repo_root}"
  pnpm --filter @stakes/contracts test
)
