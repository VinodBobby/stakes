#!/usr/bin/env bash

database_url_user() {
  local url="$1"
  local authority="${url#*://}"
  if [[ "${authority}" == "${url}" || "${authority}" != *@* ]]; then
    echo "Database URL must include a user and host" >&2
    return 1
  fi
  authority="${authority%@*}"
  printf '%s' "${authority%%:*}"
}

validate_database_url_roles() {
  : "${POSTGRES_APP_USER:?POSTGRES_APP_USER is required in production}"
  : "${POSTGRES_MIGRATION_USER:?POSTGRES_MIGRATION_USER is required in production}"
  : "${DOCKER_DATABASE_URL:?DOCKER_DATABASE_URL is required in production}"
  : "${DOCKER_DATABASE_MIGRATION_URL:?DOCKER_DATABASE_MIGRATION_URL is required for production migrations}"
  local runtime_user
  local migration_user
  runtime_user="$(database_url_user "${DOCKER_DATABASE_URL}")"
  migration_user="$(database_url_user "${DOCKER_DATABASE_MIGRATION_URL}")"
  if [[ "${POSTGRES_APP_USER}" == "${POSTGRES_MIGRATION_USER}" ]]; then
    echo "POSTGRES_APP_USER and POSTGRES_MIGRATION_USER must be different roles" >&2
    return 1
  fi
  if [[ "${runtime_user}" == "${migration_user}" ]]; then
    echo "Database URLs must use different runtime and migration roles" >&2
    return 1
  fi
  if [[ "${runtime_user}" != "${POSTGRES_APP_USER}" ]]; then
    echo "DOCKER_DATABASE_URL must use POSTGRES_APP_USER" >&2
    return 1
  fi
  if [[ "${migration_user}" != "${POSTGRES_MIGRATION_USER}" ]]; then
    echo "DOCKER_DATABASE_MIGRATION_URL must use POSTGRES_MIGRATION_USER" >&2
    return 1
  fi
}
