#!/usr/bin/env bash
set -euo pipefail

: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_APP_USER:?POSTGRES_APP_USER is required}"
: "${POSTGRES_APP_PASSWORD:?POSTGRES_APP_PASSWORD is required}"

if [[ "${POSTGRES_USER}" == "${POSTGRES_APP_USER}" ]]; then
  echo "POSTGRES_USER and POSTGRES_APP_USER must be different roles" >&2
  exit 1
fi

if ! psql -v ON_ERROR_STOP=1 \
  --username "${POSTGRES_USER}" \
  --dbname "${POSTGRES_DB}" <<'SQL'
\getenv app_user POSTGRES_APP_USER
\getenv app_password POSTGRES_APP_PASSWORD

SELECT
  set_config('stakes.app_user', :'app_user', false) AS configured_app_user,
  set_config(
    'stakes.app_password',
    :'app_password',
    false
  ) AS configured_app_password
\gset

DO $admin$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_roles
    WHERE rolname = current_user
      AND (rolsuper OR rolcreaterole)
  ) THEN
    RAISE EXCEPTION 'POSTGRES_MIGRATION_USER must be an existing elevated role';
  END IF;
END
$admin$;

DO $do$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_roles
    WHERE rolname = current_setting('stakes.app_user')
  ) THEN
    EXECUTE format(
      'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT',
      current_setting('stakes.app_user'),
      current_setting('stakes.app_password')
    );
  ELSE
    EXECUTE format(
      'ALTER ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT',
      current_setting('stakes.app_user'),
      current_setting('stakes.app_password')
    );
  END IF;
END
$do$;

SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'app_user')\gexec
GRANT USAGE ON SCHEMA public TO :"app_user";
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO :"app_user";
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO :"app_user";
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_user";
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO :"app_user";

DO $portfolio_history$
DECLARE
  app_role name := current_setting('stakes.app_user');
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

DO $verify$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_roles
    WHERE rolname = current_setting('stakes.app_user')
      AND rolcanlogin
      AND NOT rolsuper
      AND NOT rolcreatedb
      AND NOT rolcreaterole
  ) THEN
    RAISE EXCEPTION 'application role failed least-privilege validation';
  END IF;
END
$verify$;
SQL
then
  echo "POSTGRES_MIGRATION_USER must match an existing elevated role on legacy volumes" >&2
  exit 1
fi
