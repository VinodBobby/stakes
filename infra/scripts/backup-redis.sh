#!/usr/bin/env bash
set -euo pipefail

compose_file="${DOCKER_COMPOSE_FILE:-infra/docker-compose.yml}"
backup_dir="${REDIS_BACKUP_DIR:-.docker-data/backups/redis}"
retention_days="${REDIS_BACKUP_RETENTION_DAYS:-14}"
timestamp="${BACKUP_TIMESTAMP:-$(date -u +%Y%m%dT%H%M%SZ)}"
backup_file="${backup_dir}/stakes_${timestamp}.rdb"
temporary_file="${backup_file}.tmp.$$"

cleanup() {
  rm -f "$temporary_file"
}
trap cleanup EXIT

mkdir -p "$backup_dir"

docker compose -f "$compose_file" exec -T redis redis-cli --rdb - \
  > "$temporary_file"

if [[ ! -s "$temporary_file" ]]; then
  echo "Redis backup is empty: $backup_file" >&2
  exit 1
fi

temporary_dir="$(cd "$(dirname "$temporary_file")" && pwd)"
temporary_name="$(basename "$temporary_file")"
docker compose -f "$compose_file" run --rm --no-deps -T \
  --entrypoint redis-check-rdb -v "${temporary_dir}:/backup:ro" \
  redis "/backup/${temporary_name}" > /dev/null
mv "$temporary_file" "$backup_file"
trap - EXIT

if [[ "$retention_days" =~ ^[0-9]+$ ]]; then
  find "$backup_dir" -type f -name "stakes_*.rdb" -mtime +"$retention_days" -delete
fi

echo "$backup_file"
