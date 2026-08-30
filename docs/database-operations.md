# Database Operations

Postgres and Redis hold application state. Deployments may replace API and worker containers, but they must not replace either data volume.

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
2. Start `postgres` and `redis` and wait for both health checks.
3. Stop `api` and `worker` so no application process changes state during backup.
4. Create paired `pg_dump --format=custom` and Redis RDB backups with the same UTC timestamp.
5. Run `alembic upgrade head` in a one-off API container.
6. Restart `api` and `worker`, wait for health, and run the API smoke check against `/health/ready`.

This gives each deploy a point-in-time pair of rollback artifacts and prevents an unhealthy data service from being used for backup, migration, or restore.

The Compose stack also defines container health checks and an `autoheal` service. `restart: unless-stopped` handles process crashes; `autoheal` watches Docker health status and restarts unhealthy containers. Use `docker compose -f infra/docker-compose.yml ps` and `bash infra/scripts/smoke-check.sh` to see container state plus the API readiness payload when something is not working.

To roll back, keep the API and worker stopped, restore the paired Redis RDB and
Postgres dump, wait for both data services to become healthy, then start the
known-good API and worker image pair. Use the explicit guard and both backup
paths:

```sh
ROLLBACK_CONFIRM=ROLLBACK IMAGE_TAG=<old-sha> IMAGE_PREFIX=<registry> \
  infra/scripts/rollback.sh <postgres-backup.dump> <redis-backup.rdb>
```

Rollback accepts only a matching pair named
`stakes_YYYYMMDDTHHMMSSZ.dump` and `stakes_YYYYMMDDTHHMMSSZ.rdb`. The UTC
timestamp must be identical in both names.

Redis restoration covers queued Streams, pending deliveries, legacy lists, and
processing lists. Never start an older worker against a migrated database or a
Redis instance that was not restored from the matching pre-migration snapshot.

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

### Portfolio snapshot history

Portfolio persistence has two deliberate layers:

- `portfolio_snapshots` and `connected_financial_accounts` hold one current-state projection per connected account. API, worker, and UI reads use these tables for fast access.
- `portfolio_snapshot_history` is append-only and partitioned by `observation_at`. It stores normalized operational fields, request metadata, reconciliation metadata, and redacted provider evidence for reproducible reads.

History rows are keyed by `(platform_account_id, connected_financial_account_id, provider, provider_environment, provider_observation_id, observation_at, snapshot_hash)`. The observation identity uses a provider-supplied ID when available and a deterministic capture ID otherwise. The normalized content hash excludes local capture fields but retains the observation identity as a separate key, so repeated equal observations are deduplicated while equal state observed at different times is preserved. A provider correction at the same observation time is retained when its normalized content hash changes. Request hashes, observation timestamps, sync-start timestamps, warnings, and reconciliation status remain available on every history row. Raw provider payloads, credentials, and secret material are never stored.

Current projection promotion is ordered by `sync_started_at`, then `observation_at`. This prevents a slower, older refresh from overwriting a newer refresh while preserving every observation in history. History lists accept a bounded `limit` and an opaque composite cursor over `observation_at`, `sync_started_at`, and the immutable history row ID. The cursor prevents provider corrections with the same observation time from being skipped between pages. Point-in-time reads select one latest history observation at or before the requested time. Projection rebuilds delete only the selected current rows and replay the latest history row for each account.

Keep at least three future monthly partitions ahead of the current month. The default partition is a safety net, not a substitute for scheduled partition creation. The account-scoped portfolio history maintenance operation provisions the current month plus the next three months through a restricted security-definer partition function before applying retention. Apply retention per platform account through the `retention_policies` row for `data_domain = 'portfolio_snapshot_history'`; the `portfolio_snapshot_history_days` account policy field is the public setting. Prune history by `observation_at`, preserve the current projection's content anchor, and use the authorized maintenance endpoint or scheduler path. The application role has no direct delete privilege on history tables or partition DDL; pruning and partition creation use restricted security-definer functions. Back up before pruning or dropping an old partition, and verify the restore path before changing retention rules.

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
