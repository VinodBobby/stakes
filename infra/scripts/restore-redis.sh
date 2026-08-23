#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 /path/to/stakes_backup.rdb" >&2
  exit 1
fi

backup_file="$1"
compose_file="${DOCKER_COMPOSE_FILE:-infra/docker-compose.yml}"

if [[ ! -f "$backup_file" ]]; then
  echo "Redis backup file not found: $backup_file" >&2
  exit 1
fi

backup_dir="$(cd "$(dirname "$backup_file")" && pwd)"
backup_name="$(basename "$backup_file")"
if [[ ! "${backup_name}" =~ ^stakes_[0-9]{8}T[0-9]{6}Z\.rdb$ ]]; then
  echo "Redis backup filename must match stakes_YYYYMMDDTHHMMSSZ.rdb" >&2
  exit 1
fi

# The Compose Redis service enables AOF. Redis 7 ignores a standalone dump.rdb
# when AOF is enabled, so load the snapshot once without AOF and enable AOF
# dynamically. Redis then writes a native AOF base RDB and manifest. Keep
# dump.rdb for non-AOF profiles.
docker compose -f "$compose_file" run --rm --no-deps \
  --entrypoint sh \
  -v "${backup_dir}:/backup:ro" \
  redis -c "set -eu; rm -f /data/appendonly.aof /data/appendonly.aof.*; rm -f /data/appendonlydir/appendonly.aof.* /data/appendonlydir/manifest; cp /backup/${backup_name} /data/dump.rdb; redis-server --appendonly no --dir /data --daemonize yes; until redis-cli ping >/dev/null 2>&1; do sleep 0.1; done; redis-cli config set appendonly yes; while redis-cli info persistence | grep -q '^aof_rewrite_in_progress:1'; do sleep 0.1; done; redis-cli shutdown nosave"
