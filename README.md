# Stakes

Internal AI strategy and account optimization platform.

## Local Setup

```sh
pnpm install
make setup-python
docker compose -f infra/docker-compose.yml up -d postgres redis
pnpm dev
```

Node.js 24 and pnpm 10.23.0 are required for local web and contracts development.
Python 3.12 is required for local API and worker development. The Docker images and CI use Python 3.12 as well.

For development with real integrations, run commands through Doppler:

```sh
doppler setup
doppler run -- pnpm dev
doppler run -- docker compose -f infra/docker-compose.yml up api worker
```

## Verification

```sh
pnpm lint
pnpm test
pnpm build
```

## Database

Schema changes are managed with Alembic in `apps/api/migrations`.

```sh
make db-migrate
make db-backup
POSTGRES_RESTORE_CONFIRM=RESTORE make db-restore BACKUP_FILE=/path/to/stakes_backup.dump
```

The production deploy flow backs up Postgres, runs migrations, then restarts the API and worker containers. See [docs/database-operations.md](/Users/vinod.valluri/Projects/stakes/docs/database-operations.md).

## Secrets

Doppler is the source of truth for runtime secrets. `.env.example` contains only safe local defaults and required public browser config names. Do not keep Alpaca, Supabase service-role, AI-provider, object-storage, database production, or encryption secrets in local `.env` files.

See [docs/secrets.md](/Users/vinod.valluri/Projects/stakes/docs/secrets.md) for the Doppler secret inventory.
