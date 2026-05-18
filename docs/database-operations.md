# Database Operations

Postgres is application state. Deployments may replace API and worker containers, but they must not replace the Postgres data volume.

## Production Rules

- Keep Postgres on a Docker named volume. Do not run `docker compose down -v` in production.
- Keep `COMPOSE_PROJECT_NAME` stable after the first production deploy. Changing it points Compose at different volume names.
- Run every schema change through Alembic. Do not apply ad hoc DDL manually except for emergency repair.
- Take a backup before every migration.
- Keep backups off the application server as well as on the server. The local backup is only a fast rollback source.
- Test restore periodically against a throwaway database or server.

## Deployment Flow

The deploy script uses this order:

1. Pull the new API and worker images.
2. Start or keep `postgres` and `redis` running.
3. Create a `pg_dump --format=custom` backup.
4. Run `alembic upgrade head` in a one-off API container.
5. Restart `api` and `worker`.
6. Run the API smoke check against `/health/ready`.

This keeps the database available before the new application containers start and gives each deploy a point-in-time rollback artifact.

The Compose stack also defines container health checks and an `autoheal` service. `restart: unless-stopped` handles process crashes; `autoheal` watches Docker health status and restarts unhealthy containers. Use `docker compose -f infra/docker-compose.yml ps` and `bash infra/scripts/smoke-check.sh` to see container state plus the API readiness payload when something is not working.

## Migrations

Create a migration after changing schema:

```sh
cd apps/api
../../.venv/bin/python -m alembic revision -m "describe change"
```

Apply migrations locally:

```sh
make db-migrate
```

Migration style should follow expand-and-contract:

- First deploy additive, backward-compatible changes such as new nullable columns, new tables, new indexes, or dual-write support.
- Deploy application code that can read both old and new shapes.
- Backfill data in a separate job when needed.
- Later remove old columns, constraints, or code paths after the new version is stable.

Avoid long blocking migrations in a normal deploy. For large tables, prefer concurrent indexes, batched backfills, and separate maintenance windows.

## Backups

Create a backup from the running Compose Postgres service:

```sh
make db-backup
```

By default local backups are written to `.docker-data/backups/postgres`. In production set:

```sh
DOCKER_DATABASE_URL=postgresql://stakes:<password>@postgres:5432/stakes
POSTGRES_BACKUP_DIR=/var/backups/stakes/postgres
POSTGRES_BACKUP_RETENTION_DAYS=14
```

The production server should also sync backups off-box with a tool such as `restic`, `rclone`, or the object-storage provider CLI. Recommended retention:

- Hourly or per-deploy local backups for 24-48 hours.
- Daily off-box backups for 14-30 days.
- Weekly off-box backups for 8-12 weeks once real users or financial records exist.

## Restore

Restore is intentionally explicit because it replaces the target database:

```sh
POSTGRES_RESTORE_CONFIRM=RESTORE make db-restore BACKUP_FILE=/path/to/stakes_backup.dump
```

Run restore only after stopping API and worker containers or during a maintenance window.

## Future Upgrade

When production data becomes important, move Postgres to a managed database or add WAL archiving for point-in-time recovery. A nightly `pg_dump` alone is acceptable for MVP bootstrap, but it is not enough for strong recovery point objectives.
