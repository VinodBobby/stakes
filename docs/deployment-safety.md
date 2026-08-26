# Production Deployment Safety

Production uses `infra/docker-compose.yml` together with
`infra/docker-compose.production.yml`. The production override is required for
deployments. It removes host bindings for Postgres, Redis, and the API; only
Caddy publishes the edge ports. Postgres, Redis, API, and worker communicate on
an internal network. The override also requires injected production secrets,
disables demo mode, sets resource limits, and keeps application containers
read-only except for their named data volumes.

## Deployment checks

`infra/scripts/deploy.sh` pulls both immutable application images, waits for
healthy data services, stops the application containers, creates paired
Postgres and Redis backups, verifies both backup formats, and checks the
Alembic graph has one head before applying migrations. It starts the new pair
and Caddy only after the migration succeeds and waits for service health and
API readiness. The API binds to loopback for the local readiness probe; Caddy
publishes the edge endpoints.

The migration preflight catches broken or branched migration history. Schema
changes must still follow the expand-and-contract process in
[Database Operations](database-operations.md): add compatible objects first,
deploy readers and writers, backfill separately, then remove old objects in a
later release.

## Image supply chain

The publish job builds images with immutable commit tags and source metadata.
Before promotion it scans each image for high and critical vulnerabilities,
generates and uploads an SPDX SBOM, and signs the immutable digest with Cosign
keyless signing. Promotion must use the commit digest or tag produced by that
job.

The self-hosted runner uses a repository-scoped Buildx builder. Cleanup is
limited to old Buildx cache entries and dangling images carrying the Stakes
source label. It does not run broad `docker system prune` commands that could
remove another workload's resources.

## Recovery

Every deploy creates matching files named
`stakes_YYYYMMDDTHHMMSSZ.dump` and `stakes_YYYYMMDDTHHMMSSZ.rdb`. Keep a copy
off the application server. Test restore against a disposable server or
database at least monthly and record the result, backup timestamp, restore
duration, and validation checks.

If a migration or readiness check fails, keep the application pair stopped or
on the last known-good release. Do not run an Alembic downgrade against
account-scoped production data. After confirming the matching backup pair,
use the explicit rollback guard:

```sh
ROLLBACK_CONFIRM=ROLLBACK IMAGE_TAG=<old-sha> IMAGE_PREFIX=<registry> \
  infra/scripts/rollback.sh <postgres-backup.dump> <redis-backup.rdb>
```

Rollback restores both data stores before starting the old API and worker
images. Operators must verify `/health/ready`, stream pending entries, worker
jobs, and dead-letter records before reopening traffic.
