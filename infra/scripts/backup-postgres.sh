#!/usr/bin/env bash
set -euo pipefail

compose_file="${DOCKER_COMPOSE_FILE:-infra/docker-compose.yml}"
backup_dir="${POSTGRES_BACKUP_DIR:-.docker-data/backups/postgres}"
retention_days="${POSTGRES_BACKUP_RETENTION_DAYS:-14}"
timestamp="${BACKUP_TIMESTAMP:-$(date -u +%Y%m%dT%H%M%SZ)}"
backup_file="${backup_dir}/stakes_${timestamp}.dump"
temporary_file="${backup_file}.tmp.$$"

cleanup() {
  rm -f "$temporary_file"
}
trap cleanup EXIT

mkdir -p "$backup_dir"

docker compose -f "$compose_file" exec -T postgres sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --no-privileges' \
  > "$temporary_file"

if [[ ! -s "$temporary_file" ]]; then
  echo "Postgres backup is empty: $backup_file" >&2
  exit 1
fi

docker compose -f "$compose_file" run --rm --no-deps -T \
  --entrypoint pg_restore postgres --list < "$temporary_file" > /dev/null
mv "$temporary_file" "$backup_file"
trap - EXIT

if [[ "$retention_days" =~ ^[0-9]+$ ]]; then
  find "$backup_dir" -type f -name "stakes_*.dump" -mtime +"$retention_days" -delete
fi

echo "$backup_file"
