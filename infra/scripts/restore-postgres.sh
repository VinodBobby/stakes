#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 /path/to/stakes_backup.dump" >&2
  exit 1
fi

backup_file="$1"
compose_file="${DOCKER_COMPOSE_FILE:-infra/docker-compose.yml}"
database="${POSTGRES_DB:-stakes}"
user="${POSTGRES_MIGRATION_USER:-${POSTGRES_USER:-stakes}}"
app_user="${POSTGRES_APP_USER:-}"

if [[ ! -f "$backup_file" ]]; then
  echo "Backup file not found: $backup_file" >&2
  exit 1
fi

if [[ "${POSTGRES_RESTORE_CONFIRM:-}" != "RESTORE" ]]; then
  echo "This will replace database '$database' from '$backup_file'." >&2
  echo "Set POSTGRES_RESTORE_CONFIRM=RESTORE to continue." >&2
  exit 1
fi

# Validate the custom-format archive before terminating connections or dropping
# the database. Restore callers may invoke this script directly.
docker compose -f "$compose_file" run --rm --no-deps -T \
  --entrypoint pg_restore postgres --list < "$backup_file" > /dev/null

docker compose -f "$compose_file" exec -T postgres psql \
  -v ON_ERROR_STOP=1 \
  -U "$user" \
  -d postgres \
  -v database="$database" \
  -v migration_user="$user" <<'SQL'
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = :'database'
  AND pid <> pg_backend_pid();
DROP DATABASE IF EXISTS :"database";
CREATE DATABASE :"database" OWNER :"migration_user";
SQL

docker compose -f "$compose_file" exec -T postgres pg_restore \
  -U "$user" \
  -d "$database" \
  --no-owner \
  --no-privileges \
  < "$backup_file"

if [[ -n "${app_user}" ]]; then
  docker compose -f "$compose_file" exec -T postgres psql \
    -v ON_ERROR_STOP=1 \
    -U "$user" \
    -d "$database" \
    -v app_user="$app_user" <<'SQL'
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'app_user')\gexec
GRANT USAGE ON SCHEMA public TO :"app_user";
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO :"app_user";
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO :"app_user";

DO $portfolio_history$
DECLARE
  app_role name := :'app_user';
  maintenance_function regprocedure := to_regprocedure(
    'public.portfolio_snapshot_history_maintenance(text,timestamptz)'
  );
  partition_function regprocedure := to_regprocedure(
    'public.portfolio_snapshot_history_ensure_partitions(timestamptz)'
  );
BEGIN
  IF to_regclass('public.portfolio_snapshot_history') IS NOT NULL THEN
    EXECUTE format(
      'REVOKE DELETE ON TABLE public.portfolio_snapshot_history FROM %I',
      app_role
    );
  END IF;
  IF to_regclass('public.portfolio_snapshot_history_identities') IS NOT NULL THEN
    EXECUTE format(
      'REVOKE DELETE ON TABLE public.portfolio_snapshot_history_identities FROM %I',
      app_role
    );
  END IF;
  IF maintenance_function IS NOT NULL THEN
    EXECUTE format(
      'REVOKE ALL ON FUNCTION %s FROM PUBLIC',
      maintenance_function
    );
    EXECUTE format(
      'GRANT EXECUTE ON FUNCTION %s TO %I',
      maintenance_function,
      app_role
    );
  END IF;
  IF partition_function IS NOT NULL THEN
    EXECUTE format(
      'REVOKE ALL ON FUNCTION %s FROM PUBLIC',
      partition_function
    );
    EXECUTE format(
      'GRANT EXECUTE ON FUNCTION %s TO %I',
      partition_function,
      app_role
    );
  END IF;
END
$portfolio_history$;
SQL
fi
