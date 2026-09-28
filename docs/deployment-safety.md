# Production Deployment Safety

Production uses `infra/docker-compose.yml` together with
`infra/docker-compose.production.yml`. The production override is required for
deployments. It binds the API to `127.0.0.1:8000` for the local Cloudflare
connector, while only Caddy publishes public edge ports. Postgres, Redis, API,
and worker communicate on internal networks. The override also requires
injected production secrets, disables demo mode, sets resource limits, and keeps
application containers read-only except for their named data volumes.

## Deployment checks

`infra/scripts/deploy.sh` resolves and verifies both signed immutable application
image digests, waits for healthy data services, gracefully drains the edge and
application containers, creates paired
Postgres and Redis backups, provisions and validates the least-privilege
application role for both new and existing Postgres volumes, verifies both
backup formats, and checks the Alembic graph has one head before applying
migrations. The migration URL is passed through a protected temporary env file,
not a process argument. It starts the new pair as a canary without edge traffic,
checks API, worker, and Redis health, then probes the API on the server's
loopback port with an HTTP 200 requirement before leaving Caddy promoted. A failed check removes the
promoted Caddy instance, leaves traffic drained, and prints the Compose service
state for recovery.

For a legacy Postgres volume, set `POSTGRES_MIGRATION_USER` to the existing
elevated role before the first hardened deployment. The provisioning step
validates that role and then creates or updates the separate application role.
Later deployments remain idempotent.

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
job. The deploy job resolves each commit tag to a digest and verifies its
Cosign certificate identity and OIDC issuer before pulling it. Production
runtime containers receive only the least-privilege database URL; the elevated
migration URL is injected into one-off Alembic containers and restore commands.
Rollback performs the same digest and Cosign verification before stopping
services. Image-signature and migration-compatibility bypasses are rejected in
production.

The hosted Ubuntu publish job builds and pushes with BuildKit. It uses the
registry-backed application cache and prunes only old or over-limit BuildKit
cache entries on that hosted runner. The self-hosted production runner only
pulls and deploys signed images. It does not build images or prune BuildKit
storage on the Docker daemon that hosts Postgres and Redis. If stale BuildKit
volumes must be removed, first verify that each volume belongs to this
repository's old builder, then remove only those verified volumes. Never use a
broad volume-prune command on the production daemon.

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

Rollback validates the Postgres and Redis artifacts and the old signed image
pair before stopping services. It restores both data stores before starting the
old API and worker images. Operators must verify `/health/ready`, stream pending
entries, worker jobs, and dead-letter records before reopening traffic.
