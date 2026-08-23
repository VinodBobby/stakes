#!/usr/bin/env bash
set -euo pipefail

compose_file="${DOCKER_COMPOSE_FILE:-infra/docker-compose.yml}"
backup_dir="${POSTGRES_BACKUP_DIR:-.docker-data/backups/postgres}"
retention_days="${POSTGRES_BACKUP_RETENTION_DAYS:-14}"
timestamp="${BACKUP_TIMESTAMP:-$(date -u +%Y%m%dT%H%M%SZ)}"
backup_file="${backup_dir}/stakes_${timestamp}.dump"

mkdir -p "$backup_dir"

docker compose -f "$compose_file" exec -T postgres sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --no-privileges' \
  > "$backup_file"

if [[ "$retention_days" =~ ^[0-9]+$ ]]; then
  find "$backup_dir" -type f -name "stakes_*.dump" -mtime +"$retention_days" -delete
fi

echo "$backup_file"
