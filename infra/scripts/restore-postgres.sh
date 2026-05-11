#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 /path/to/stakes_backup.dump" >&2
  exit 1
fi

backup_file="$1"
compose_file="${DOCKER_COMPOSE_FILE:-infra/docker-compose.yml}"
database="${POSTGRES_DB:-stakes}"
user="${POSTGRES_USER:-stakes}"

if [[ ! -f "$backup_file" ]]; then
  echo "Backup file not found: $backup_file" >&2
  exit 1
fi

if [[ "${POSTGRES_RESTORE_CONFIRM:-}" != "RESTORE" ]]; then
  echo "This will replace database '$database' from '$backup_file'." >&2
  echo "Set POSTGRES_RESTORE_CONFIRM=RESTORE to continue." >&2
  exit 1
fi

docker compose -f "$compose_file" exec -T postgres psql -U "$user" -d postgres <<SQL
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = '$database'
  AND pid <> pg_backend_pid();
DROP DATABASE IF EXISTS "$database";
CREATE DATABASE "$database" OWNER "$user";
SQL

docker compose -f "$compose_file" exec -T postgres pg_restore \
  -U "$user" \
  -d "$database" \
  --no-owner \
  --no-privileges \
  < "$backup_file"
