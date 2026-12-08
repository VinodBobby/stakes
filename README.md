# Stakes

Internal AI strategy and account optimization platform.

## Architecture

Stakes is a monorepo with independently deployable web, API, and worker services.

```text
apps/web        Next.js UI deployed to Vercel
apps/api        FastAPI service deployed as a Docker container
apps/worker     Python background worker deployed as a Docker container
packages/contracts
                Shared TypeScript contracts and validation schemas
infra           Docker Compose, Caddy, deployment, smoke check, backup, and restore scripts
```

Production is split between Vercel and a separate server. Cloudflare owns the public edge for the app and API domains, Vercel hosts the UI, and the API stack runs on the server with Docker.

```mermaid
flowchart LR
  User["Internal user"] --> Cloudflare["Cloudflare<br/>DNS / TLS / WAF / proxy"]
  Cloudflare --> Vercel["Vercel<br/>Next.js UI"]
  Cloudflare --> Caddy["Server origin proxy<br/>Caddy"]
  Caddy --> API["API container<br/>FastAPI"]

  Vercel --> Supabase["Supabase<br/>Auth / SSO"]
  Vercel --> API

  API --> Supabase
  API --> Postgres["Postgres container<br/>application database"]
  API --> Redis["Redis container<br/>queue / coordination"]
  Redis --> Worker["Worker container<br/>background jobs"]
  Worker --> Postgres
  API --> Alpaca["Alpaca APIs<br/>paper / real / market data"]
  Worker --> Alpaca

  Doppler["Doppler secrets"] --> Vercel
  Doppler --> API
  Doppler --> Worker
  Doppler --> Postgres
  Doppler --> Redis
```

### Runtime Responsibilities

- `apps/web` is the browser UI. It uses browser-safe Supabase settings and `NEXT_PUBLIC_API_BASE_URL` to call the backend.
- `apps/api` is the backend boundary. It exposes public health endpoints, requires bearer auth for application routes, validates Supabase-issued identity, talks to Postgres and Redis, and keeps broker, AI, database, and service-role secrets off the browser.
- `apps/worker` is the background processing runtime. It is designed around account-scoped jobs such as account sync, AI generation, backtests, paper execution, reconciliation, connector sandboxing, and notifications.
- `packages/contracts` contains shared TypeScript types and Zod schemas used by the UI and contract-facing code.
- `infra/docker-compose.yml` defines the server-side runtime: `postgres`, `redis`, `api`, `worker`, and optional `caddy` edge profile.

### Alpaca Integration

Alpaca is integrated only from backend runtimes. The browser never receives Alpaca keys or calls Alpaca directly.

Both `apps/api` and `apps/worker` include an Alpaca settings adapter that reads these Doppler-injected environment variables:

```text
ALPACA_PAPER_API_KEY
ALPACA_PAPER_API_SECRET
ALPACA_PAPER_API_URL
ALPACA_REAL_API_KEY
ALPACA_REAL_API_SECRET
ALPACA_REAL_API_URL
ALPACA_MARKET_DATA_API_URL
```

The adapter separates paper trading credentials from real trading credentials and exposes `credentials_for("paper")` and `credentials_for("real")`. If URL variables are not set, it defaults to Alpaca's standard endpoints:

```text
https://paper-api.alpaca.markets
https://api.alpaca.markets
https://data.alpaca.markets
```

Requests authenticate with Alpaca's legacy headers:

```text
APCA-API-KEY-ID
APCA-API-SECRET-KEY
```

The intended flow is:

1. The UI calls the Stakes API for connected account setup, account sync, market data, backtests, and paper deployment actions.
2. The API validates the user and platform account context, then uses the configured Alpaca paper, real, or market-data credentials as needed.
3. Long-running work is queued through Redis.
4. The worker consumes account-scoped jobs such as `account_sync`, `data_ingestion`, `backtest`, `paper_execution`, and `reconciliation`, then calls Alpaca from the server side.
5. Results, snapshots, job state, and audit records are persisted in Postgres.

The API calls Alpaca paper trading endpoints for account, positions, asset validation, paper order submission, and order reconciliation when `ALPACA_PAPER_API_KEY` and `ALPACA_PAPER_API_SECRET` are configured. Configured backtests fetch historical bars from the Alpaca market-data endpoint with `ALPACA_MARKET_DATA_API_KEY` and `ALPACA_MARKET_DATA_API_SECRET`, then record normalized OHLCV provenance in immutable evidence. Static sample adapters require `STAKES_DEMO_MODE=true` with a local/test environment and local/test auth mode; shared and production runtimes cannot select fixtures. Live-money trading remains disabled.

### Production Broker Credential Setup

The broker setup surface supports provider-specific account detail capture for
Alpaca, Charles Schwab, and Robinhood Crypto. Supabase remains the credential
store: the API writes raw secrets through service-role RPC calls into Supabase
Vault and returns only metadata to the browser. Schwab and Robinhood Crypto are
currently stored as pending validation records so OAuth refresh, signed request
construction, account sync, live order placement, and reconciliation can be
implemented behind separate backend adapters before live automation is enabled.
The account-linking UI also separates stored broker routes from synced balances:
existing connected financial accounts show equity, cash, and buying power, while
new Schwab and Robinhood routes remain pending until their provider sync adapter
pulls balances. Multiple routes per provider are supported for a single platform
user, with one default route per provider/environment.

See [docs/production-broker-integrations.md](/Users/vinod.valluri/Projects/stakes/docs/production-broker-integrations.md) for provider setup fields, official documentation links, and current execution limitations.

### Data And Secrets

Supabase is the identity provider and the store for user profiles, user account management, platform account memberships, and identity-to-account mappings. Quotes, trends, strategies, AI artifacts, backtests, execution records, jobs, and other trading/product data live in the self-hosted Postgres pod database. Redis is used for queueing and lightweight worker coordination.

Doppler is the source of truth for secrets. Committed files should contain only safe local defaults and public browser config names. The web app receives only `NEXT_PUBLIC_*` values. The API, worker, migrations, database, Redis, broker integrations, AI provider, object storage, and encryption settings receive server-only values through Doppler at runtime.

### Deployment Flow

The UI deploys to Vercel. The API and worker are built as Docker images and deployed to the separate server. The deployment script pulls both immutable images, waits for Postgres and Redis health, stops the API and worker, creates paired Postgres and Redis backups, runs Alembic migrations through the API image, restarts the API and worker containers, waits for health, and prunes old Docker images. Rollback restores the matching database dump and Redis RDB before starting the known-good image pair.

Cloudflare routes the public frontend domain to Vercel and the public API domain to the server origin proxy. Postgres, Redis, and worker ports should not be exposed publicly.

See [docs/mvp-architecture.md](/Users/vinod.valluri/Projects/stakes/docs/mvp-architecture.md), [docs/secrets.md](/Users/vinod.valluri/Projects/stakes/docs/secrets.md), and [docs/database-operations.md](/Users/vinod.valluri/Projects/stakes/docs/database-operations.md) for the deeper operating model. See [docs/recommendation-engine-design.md](docs/recommendation-engine-design.md) for the daily scan, entry plan, and repositioning design.

## Local Setup

Backtests and other API-backed screens require the API service on port 8000;
`pnpm dev` starts only the web app. For local demo data, set
`apps/web/.env.local` to:

```dotenv
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
NEXT_PUBLIC_LOCAL_API_AUTH_TOKEN=local-dev-token
```

```sh
pnpm install
make setup-python
docker compose --env-file .env.example up -d postgres redis api worker
pnpm dev
```

Before submitting a backtest, verify that
[`http://127.0.0.1:8000/health`](http://127.0.0.1:8000/health) responds.

For notification development, start the local SMTP sink in the optional `dev`
profile. It is not part of the normal stack and does not deliver mail.

```sh
docker compose -f infra/docker-compose.yml --profile dev up -d mailpit
```

Node.js 24 and pnpm 10.23.0 are required for local web and contracts development.
Python 3.12 is required for local API and worker development. The Docker images and CI use Python 3.12 as well.

For development with real integrations, run commands through Doppler:

```sh
doppler setup
doppler run -- pnpm dev
doppler run -- docker compose up -d --force-recreate api worker
```

Compose cannot fetch Doppler secrets from `DOPPLER_TOKEN` by itself. Wrap the
Compose command with `doppler run` so Doppler injects the configured values for
Compose interpolation. For Supabase-backed API and worker containers, the
selected Doppler config must set `STAKES_AUTH_MODE=supabase`,
`STAKES_ENVIRONMENT=shared`, and `STAKES_DEMO_MODE=false`. The local demo
command above loads `.env.example`, which enables demo data and local
authentication.

Application API routes require `Authorization: Bearer <token>`. In shared and
production environments, set `STAKES_AUTH_MODE=supabase`,
`SUPABASE_URL`, and `SUPABASE_PUBLISHABLE_KEY` so FastAPI validates Supabase
session tokens through Supabase Auth. Local demos can set
`STAKES_AUTH_MODE=local`, `STAKES_LOCAL_AUTH_TOKEN`, and
`NEXT_PUBLIC_LOCAL_API_AUTH_TOKEN`, but that mode should not be used outside
local development.

## API Documentation

See [API Architecture](docs/api-architecture.md) for a diagram of the API
components, route groups, data stores, background work, and external services.

Start the API, then open [Swagger UI](http://localhost:8000/docs) to inspect
the live request and response schemas. The OpenAPI document is available at
`http://localhost:8000/openapi.json`.

The notification and subscription endpoint guide, including required scopes,
request examples, public lifecycle routes, and CSV import fields, is in
[docs/notifications-api.md](/Users/vinod.valluri/Projects/stakes/docs/notifications-api.md).

## Verification

```sh
pnpm lint
pnpm test
pnpm build
```

Runtime checks:

```sh
curl http://localhost:8000/health
curl http://localhost:8000/health/ready
bash infra/scripts/smoke-check.sh
docker compose -f infra/docker-compose.yml ps
```

The disposable cross-service integration suite starts isolated Postgres and
Redis containers, validates migration rollback and replay, exercises worker
retry and recovery paths, and runs the shared contracts:

```sh
make setup-python
pnpm install --frozen-lockfile
bash infra/scripts/run-integration-tests.sh
```

Set `STAKES_TEST_POSTGRES_PORT` or `STAKES_TEST_REDIS_PORT` when the default
local test ports are already in use. The runner removes its containers before
it exits.

The cross-service integration suite is owned by the Stakes maintainers. If a
test is quarantined, record the test name, failure evidence, owner, and
tracking story in the originating STAKES work item. Quarantine is temporary;
the owner must re-enable the test after the fix is verified.

`/health` only verifies that the API process is alive. `/health/ready` verifies Postgres, Redis, and Alpaca paper runtime configuration, and reports missing environment variable names when Doppler injection is not working. Docker Compose health checks use readiness, and the `autoheal` service restarts containers labeled `autoheal=true` when Docker marks them unhealthy.

## Database

Schema changes are managed with Alembic in `apps/api/migrations`.

```sh
make db-migrate
make db-backup
POSTGRES_RESTORE_CONFIRM=RESTORE make db-restore BACKUP_FILE=/path/to/stakes_backup.dump
```

The production deploy flow creates paired Postgres and Redis backups after data-service health checks, runs migrations, then restarts the API and worker containers. See [docs/database-operations.md](/Users/vinod.valluri/Projects/stakes/docs/database-operations.md) for the rollback command and recovery guarantees.

## Secrets

Doppler is the source of truth for runtime secrets. `.env.example` contains only safe local defaults and required public browser config names. Do not keep Alpaca, Supabase service-role, AI-provider, object-storage, database production, or encryption secrets in local `.env` files.

See [docs/secrets.md](/Users/vinod.valluri/Projects/stakes/docs/secrets.md) for the Doppler secret inventory.
