# Stakes MVP Architecture

## Objective

Build a low-cost internal AI strategy and account optimization platform that supports:

- Internal login with admin and regular user profiles.
- Platform accounts that isolate users, strategies, data, connected financial accounts, jobs, and audit events.
- Admin users who can manage and switch between assigned platform accounts.
- Regular users who can access only their assigned platform account.
- Alpaca paper connected financial account setup and aggregation.
- Historical data ingestion for backtesting.
- AI-assisted strategy creation with auditability.
- Deterministic backtests in background workers.
- Strategy comparison, risk review, and paper deployment.
- A live-readiness foundation without autonomous live trading.

The MVP should optimize for a small internal user base, low infrastructure cost, clear audit trails, and a path to controlled live execution later.

## Terminology

Use these terms consistently:

- `Platform Account`: the internal workspace/account that users belong to. It controls access, strategy ownership, account-level settings, and account switching.
- `Connected Financial Account`: an external brokerage, paper trading, bank, or investment account connected under a platform account. Alpaca paper and live accounts are connected financial accounts.
- `Account Admin`: an admin profile user assigned to manage one or more platform accounts.
- `Regular User`: a user assigned to exactly one platform account.

Avoid using `account` alone in schema, API, and UI labels where it could mean either a platform account or a connected financial account.

The canonical connected-account, portfolio, and strategy-deployment model is
defined in [Connected Account, Portfolio, and Deployment Model](connected-account-portfolio-deployment-model.md).

## Architecture Decision Summary

Recommended MVP shape:

- Monorepo with one web app, one API service, shared contracts, and worker packages.
- Cloudflare as the public edge for frontend and API domains.
- Vercel for UI hosting behind Cloudflare-managed DNS/proxy.
- Supabase Auth as the identity provider.
- One 16 GB RAM / 100 GB storage VPS for the MVP Docker runtime.
- Self-hosted PostgreSQL in Docker for application data on the VPS.
- Account-scoped data model with mandatory `platform_account_id` on every tenant-owned table.
- Backend account-context authorization on every account-scoped API request.
- Dockerized API service.
- Dockerized background worker service.
- Redis in Docker for queueing and lightweight job coordination.
- Object storage for large artifacts, preferably Cloudflare R2 or self-hosted MinIO for MVP.
- Doppler as the source of truth for application and infrastructure secrets.
- GitHub Actions for CI, Docker image builds, image publishing, and deployment automation.
- GitHub Container Registry for MVP Docker images.
- Alpaca as the first broker and market data provider.
- AI provider isolated behind a backend-only adapter.

The important split is that Supabase owns identity and user/account management, while the application database remains self-hosted. Supabase stores user profiles, platform account management records, memberships, and identity-to-platform-account mappings. The API validates Supabase-issued JWTs and resolves the authorized platform account context from Supabase. Quotes, market trends, strategies, AI artifacts, backtests, executions, jobs, audit events, and other trading/product data live in the self-hosted Postgres pod database.

## Fit Against Updated Requirements

The original infrastructure still checks out. Vercel, Supabase Auth, Doppler, GitHub Actions, a self-hosted Postgres database, a Dockerized API, and Dockerized workers remain appropriate for the cost-minimized MVP.

The architecture needs these additions for the updated multi-user, multi-platform-account requirements:

- Add first-class `platform_accounts`, `profiles`, and `platform_account_memberships` in Supabase.
- Rename external broker records from generic `account_connections` to `connected_financial_accounts`.
- Add explicit active account context for admin users.
- Scope strategies, AI artifacts, data sources, datasets, backtests, deployments, jobs, alerts, audit events, and connected financial accounts by `platform_account_id`.
- Add account-context middleware in the API.
- Make route shapes account-scoped for account-owned resources.
- Include `profile_type` and `platform_account_id` in audit events and security logs.
- Add UI surfaces for Admin Profile, Regular User Profile, account switching, and platform account settings.

No additional compute tier is required for the updated document. Cloudflare should be added as the public edge for DNS, TLS, WAF/rate limiting, and proxying to the Vercel frontend and VPS-hosted API.

## Cost-Minimized MVP Deployment

### Recommended Starting Deployment

| Component | MVP choice | Why |
| --- | --- | --- |
| Edge, DNS, TLS, WAF | Cloudflare | Public entry point for frontend and API domains, with DNS, TLS, caching, and basic protection. |
| UI hosting | Vercel Hobby or Pro behind Cloudflare | Fastest frontend deployment and preview URLs while Cloudflare owns the public domain edge. |
| Auth | Supabase Auth | Handles login now and can support enterprise SSO later. |
| Deployment server | 16 GB RAM / 100 GB storage VPS | Sufficient for MVP Docker hosting if large artifacts and backups are kept off-box. |
| App DB | Self-hosted PostgreSQL Docker container on the VPS | Keeps application data and costs under direct control. |
| API | Docker container on the VPS, exposed through Cloudflare | Avoids serverless timeout/connection issues for broker/data workflows. |
| Workers | Docker container on the VPS | Cheapest way to run backtests, ingestion, sync, and paper jobs. |
| Queue | Redis Docker container on the VPS | Simple async job queue and scheduler backend. |
| Object storage | Cloudflare R2, S3, or MinIO | Stores CSV uploads, generated code, backtest artifacts, logs. |
| Secrets | Doppler | Centralized secrets, environment separation, auditability, and cleaner CI/deploy handling. |
| CI/CD | GitHub Actions | Builds, tests, Docker image publishing, and deployment automation from the monorepo. |
| Container registry | GitHub Container Registry | Lowest-friction registry for GitHub Actions-built API and worker images. |
| Monitoring | Structured logs plus Sentry or Logtail optional | Start simple; add paid tools only when failures become costly. |

### Single-VPS MVP Topology

Run these containers on one 16 GB RAM / 100 GB storage VPS at the start:

- `postgres`: application database.
- `redis`: job queue and scheduler state.
- `api`: backend REST API.
- `worker`: background jobs.
- `scheduler`: optional thin process for recurring sync/rebalance jobs. This can also run inside the worker at first.
- `minio`: optional if using self-hosted object storage instead of R2/S3.

Use Cloudflare for public DNS, TLS, WAF/rate limiting, and proxying. Use Caddy or Traefik on the VPS as the private origin reverse proxy for Docker services.

Expose through Cloudflare:

- `app.stakes.internal-domain.com`: frontend on Vercel.
- `api.stakes.internal-domain.com`: API service on the VPS.

Do not publicly expose:

- Postgres.
- Redis.
- Worker or scheduler ports.
- MinIO, unless there is a specific reason; prefer Cloudflare R2 or another external object store for MVP.

### MVP Server Sizing

A 16 GB RAM / 100 GB storage VPS is sufficient for the MVP Docker stack under these assumptions:

- Small internal user base.
- Daily-bar historical data for MVP.
- One API container.
- One worker container consuming multiple queues.
- One Redis container.
- One Postgres container.
- Object storage used for CSV uploads, generated code, backtest artifacts, logs, and backups.
- Backtests are queued and concurrency-limited.

Suggested starting resource budget:

| Service | Starting allocation | Notes |
| --- | --- | --- |
| Postgres | 4-6 GB RAM, 40-50 GB disk target | Biggest local state holder; monitor growth and backup size. |
| API | 1-2 GB RAM | Should remain light if long work goes to workers. |
| Worker | 4-6 GB RAM | Limit concurrent backtests to avoid memory pressure. |
| Redis | 512 MB-1 GB RAM | Queue metadata only; do not store large artifacts. |
| Reverse proxy and system overhead | 1-2 GB RAM | Includes Caddy/Traefik, Docker, OS, monitoring agent. |

The 100 GB disk is the tighter constraint. Keep these off the VPS where practical:

- Backtest artifact files.
- Uploaded CSVs.
- Connector samples.
- Long-retention job logs.
- Database backup archives.
- Historical market data beyond the active MVP universe.

Use volume alerts at 70% and 85% disk utilization. If local Postgres data plus Docker images regularly exceed 70 GB, the first infrastructure upgrade should be moving Postgres to managed storage or increasing VPS disk size.

### Hourly Market Data Storage

A 200 GB VPS can support hourly candles for a constrained MVP universe, but it should not be treated as enough for a broad market-data warehouse.

Use this rule of thumb:

- Daily bars: safe to store locally for the MVP universe.
- Hourly bars for hundreds to a few thousand symbols over several years: likely workable on 200 GB if artifacts, backups, and logs are off-box.
- Hourly bars for broad U.S. equity coverage, long history, multiple adjusted/unadjusted variants, or repeated experiment snapshots: not a good fit for local VPS storage.
- Minute bars or tick data: out of scope for local MVP storage.

Recommended MVP approach for hourly bars:

1. Use Alpaca Historical Bars APIs directly for hourly data during ingestion and backtest preparation.
2. Cache only the exact symbol universe, timeframe, date range, feed, adjustment setting, and data version used by a backtest.
3. Store reusable cached hourly datasets in Postgres only when they are small and frequently reused.
4. Store larger hourly extracts as partitioned files in R2/S3/MinIO, with metadata in Postgres.
5. Add a TTL or retention policy for exploratory hourly datasets.

This keeps backtests reproducible without requiring the VPS to permanently store every possible hourly candle. Alpaca's stock and crypto historical bars endpoints support hourly timeframes, including `1Hour`, so the API can remain the source of truth for uncached hourly requests.

Runtime secrets should be injected from Doppler, not stored in committed files or long-lived plaintext `.env` files on the VPS. The VPS can use a narrowly scoped Doppler service token for the target environment, and containers can be started through `doppler run` or generated ephemeral environment files owned by the deploy process.

The repository's `.env.example` should contain only safe local defaults and public browser config names. It should not list backend token placeholders in a way that encourages developers to keep real Alpaca, Supabase service-role, AI-provider, object-storage, or encryption secrets in a local file.

### CI/CD And Image Build Flow

Use GitHub Actions for repeatable builds and deployments:

1. Pull request workflow:
   - Install dependencies.
   - Run lint checks.
   - Run unit tests.
   - Build the web app, API image, and worker image.
   - Do not deploy.
2. Main branch workflow:
   - Run the same checks.
   - Build Docker images for `apps/api` and `apps/worker`.
   - Tag images with commit SHA and optionally `latest`.
   - Push images to GitHub Container Registry.
   - Deploy the published images to the VPS from the same workflow.
3. Deployment job:
   - Run on the repo's self-hosted GitHub Actions runner installed on the VPS.
   - Keep image builds, scans, and publishing on hosted Ubuntu runners.
   - Authenticate Docker to GitHub Container Registry with the workflow `GITHUB_TOKEN`.
   - Pull the newly built images.
   - Start Postgres and Redis without replacing their data volumes.
   - Take a Postgres backup before schema changes.
   - Run database migrations as a one-off API container command.
   - Restart API and worker containers.
   - Run a smoke check against `/health`.

Keep GitHub Actions secrets minimal:

- `DOPPLER_TOKEN` for CI-only secrets, scoped to the CI environment.
- GitHub-provided `GITHUB_TOKEN` for publishing images to GitHub Container Registry where possible.

The self-hosted runner deployment path does not require `DEPLOY_HOST`, `DEPLOY_USER`, or `DEPLOY_SSH_KEY` because deploy commands execute directly on the target server.

Do not store Alpaca keys, AI-provider keys, database passwords, encryption keys, or Supabase service-role keys directly in GitHub Actions secrets unless there is no practical alternative. Store those in Doppler and fetch them at build/deploy/runtime with least-privilege service tokens. Alpaca paper and live credentials must stay separate.

### Environment Model

Use separate Doppler projects/configs for environment isolation:

- `dev`: local development.
- `preview`: optional pull request or shared staging environment.
- `staging`: pre-production validation.
- `prod`: production.

Recommended secret groups:

- Auth: Supabase project URL, anon key, JWT settings, service-role key.
- Database: Postgres URL and migration URL.
- Queue: Redis URL.
- Broker: `ALPACA_PAPER_API_KEY`, `ALPACA_PAPER_API_SECRET`, `ALPACA_PAPER_API_URL`, `ALPACA_REAL_API_KEY`, `ALPACA_REAL_API_SECRET`, `ALPACA_REAL_API_URL`, and `ALPACA_MARKET_DATA_API_URL`.
- AI: model provider API keys.
- Storage: R2/S3/MinIO credentials.
- Security: credential encryption key, signing secrets, webhook secrets.
- Deploy: non-application deployment tokens where needed.

The web app should receive only public browser-safe values, such as Supabase URL and anon key. API, worker, scheduler, migration, and deployment secrets stay server-side.

### When To Upgrade

Do not split infrastructure until one of these is true:

- Backtests are slowing API response or worker throughput.
- Database backups and uptime need stronger guarantees.
- Paper trading reliability requires isolated workers.
- SAML SSO becomes mandatory.
- Multiple users run heavy experiments concurrently.
- VPS memory, CPU, or disk utilization is frequently above safe thresholds.
- Postgres data, Docker images, and local logs are pushing the 100 GB disk limit.

Likely first upgrades:

1. Move Postgres to a managed database.
2. Split API and worker onto separate VPS instances.
3. Use managed Redis.
4. Increase VPS disk or move large artifacts and historical datasets fully to R2/S3.
5. Add cloud KMS or HSM-backed encryption if broker credential risk or compliance needs outgrow application-managed encryption keys in Doppler.
6. Move from Vercel Hobby to Pro if team features, support, or limits require it.

## Component Map

```mermaid
flowchart LR
  User["Internal user"] --> CF["Cloudflare<br/>DNS / TLS / WAF"]
  CF --> Web["Web UI<br/>Vercel / Next.js"]
  CF --> API
  GH["GitHub Actions"] --> Registry["GitHub Container Registry"]
  GH --> Vercel["Vercel deploy"]
  GH --> VPS["VPS deploy"]
  Doppler["Doppler secrets"] --> GH
  Doppler --> Vercel
  Doppler --> VPS
  Registry --> API
  Registry --> Worker
  Web --> Auth["Supabase Auth"]
  Web --> API["API service<br/>Docker"]
  API --> Auth
  API --> DB["Postgres<br/>Docker"]
  API --> Redis["Redis queue<br/>Docker"]
  API --> Obj["Object storage<br/>R2/S3/MinIO"]
  API --> Alpaca["Alpaca APIs"]
  API --> AI["AI provider"]
  Redis --> Worker["Worker service<br/>Docker"]
  Worker --> DB
  Worker --> Obj
  Worker --> Alpaca
  Worker --> AI
```

## Monorepo Layout

Use one repository with clear package boundaries:

```text
apps/
  web/                  # Next.js UI deployed to Vercel
  api/                  # Backend API service deployed as Docker container
  worker/               # Background workers deployed as Docker container

packages/
  contracts/            # Shared API types, enums, Zod schemas, OpenAPI generated types
  db/                   # Migrations, schema helpers, query helpers
  strategy-engine/      # Deterministic strategy spec evaluation
  backtest-engine/      # Deterministic backtest logic
  risk-engine/          # Shared risk checks used by API and workers
  connectors/           # Alpaca and future provider adapters
  config/               # Shared config loading and validation

infra/
  docker-compose.yml
  caddy/
  scripts/              # deploy, smoke check, Postgres backup, Postgres restore

.github/
  workflows/
    ci.yml              # lint, test, build, backend image publish, and deploy

docs/
  mvp-architecture.md
  database-operations.md
  secrets.md
```

Keep frontend and backend independently deployable, but share contracts and deterministic business logic through packages.

## Technology Choices

### Frontend

Recommended:

- Next.js with TypeScript.
- Cloudflare-managed public app domain pointed to Vercel.
- Supabase client only for browser auth.
- Server-side API calls to the backend API using Supabase JWT bearer tokens.
- Charting with a lightweight library such as Recharts or Tremor-style primitives.

Screens:

- Login.
- Admin Profile.
- Regular User Profile.
- Platform account dashboard.
- Platform account settings.
- Connected financial accounts.
- AI Strategy Foundry.
- Strategy registry.
- Backtest lab.
- Experiment leaderboard.
- Portfolio optimizer.
- Paper deployment dashboard.
- Connector lab.
- Audit and system health.

### API Service

Recommended:

- FastAPI or NestJS.
- Prefer FastAPI if the team expects Python-heavy backtesting and quant logic.
- Prefer NestJS if the team strongly wants TypeScript end to end.

For this product, FastAPI is the practical MVP default because backtesting, optimization, and data tooling are likely Python-first.

Responsibilities:

- Serve behind Cloudflare and the VPS reverse proxy.
- Validate Supabase JWTs.
- Resolve profile type: `admin` or `regular_user`.
- Resolve active platform account context.
- Authorize every account-scoped request against platform account membership.
- Own all broker credential access.
- Own all service-role and AI-provider keys.
- Provide REST APIs for UI.
- Submit jobs to Redis.
- Write audit events for sensitive actions.
- Enforce kill switch and execution guardrails.

### Worker Service

Recommended:

- Lightweight Python worker for queue handling, synchronization,
  notifications, paper execution, and non-LEAN worker handlers.
- Keep the LEAN compute image separate for future backtest and optimization
  execution.

Worker queues:

- `data_ingestion`
- `account_sync`
- `ai_generation`
- `backtest`
- `optimization`
- `paper_execution`
- `reconciliation`
- `connector_sandbox`
- `notifications`

The MVP runs the lightweight worker image. Add the LEAN compute image only
when backtest or optimization execution is implemented.

### Database

Recommended:

- PostgreSQL 16+.
- Migrations with Alembic if using Python, or Prisma/Drizzle if using TypeScript.
- Application-level authorization in the API.
- Optional database Row Level Security later, but do not rely on it for MVP if all application reads go through the API.

Core schemas:

- `identity`: Supabase-owned users, profiles, user settings, and auth mappings.
- `platform`: Supabase-owned platform accounts, memberships, account settings, and switch events.
- `connected_accounts`: connected financial accounts, credentials, snapshots, positions, orders, fills.
- `data`: Postgres-owned data sources, datasets, versions, quotes, market trends, market bars, uploads, quality checks.
- `ai`: artifacts, prompt runs, generated code.
- `strategies`: strategies, versions, parameters, lifecycle events.
- `backtests`: runs, metrics, trades, equity curves, artifacts.
- `optimization`: runs, recommendations, target allocations.
- `execution`: deployments, execution runs, order intents, risk checks, reconciliation.
- `ops`: jobs, alerts, audit events.

## Auth Model

MVP profile types:

- `admin`
- `regular_user`

Rules:

- Every user has exactly one active profile type.
- Every regular user belongs to exactly one active platform account.
- Admin users may be assigned to multiple platform accounts.
- Every platform account has one designated account admin.
- Admin users must select an active platform account before accessing account-scoped data.
- Regular users automatically operate inside their assigned platform account.
- Frontend account switching is a convenience only; backend authorization is the source of truth.

Flow:

1. User logs in through Supabase Auth.
2. UI receives a Supabase access token.
3. UI calls `GET /me` and `GET /me/accounts`.
4. API validates the token against Supabase JWT settings.
5. API maps Supabase `sub` to local `users.external_auth_id`.
6. API loads the local profile and allowed platform accounts.
7. Regular users receive one fixed active account context.
8. Admin users select an active account context.
9. API validates every account-scoped route against the selected or requested `platform_account_id`.

Do not expose:

- Alpaca keys.
- AI-provider keys.
- Supabase service-role key.
- Database credentials.
- Encryption keys.

Store these secrets in Doppler and expose them only to the runtime that needs them. Frontend builds should receive only browser-safe public config. Backend CI jobs and deployment jobs should use separate Doppler service tokens with the minimum environment scope needed.

SSO note: make SAML SSO a configuration extension, not an MVP blocker. The MVP can start with approved internal accounts through Supabase Auth, while keeping the user mapping compatible with SAML identities later.

## Backend Modules

### Auth And Access

- JWT validation.
- Local user mapping.
- Profile resolution.
- Platform account membership checks.
- Active account context validation.
- Admin profile and regular user profile permissions.
- Audit identity propagation.

### Platform Account Service

- Platform account CRUD for authorized admins.
- Account metadata and settings.
- Account admin assignment.
- Account membership management.
- Account switch event logging.

### Account Connector Service

- Alpaca paper connection.
- Live account read-only connection.
- Credential encryption.
- Account sync.
- Position/order normalization.
- Account snapshots.
- Staleness detection.
- Validation that connected financial accounts belong to the active platform account.

### Data Catalog Service

- Data source registry.
- Symbol universe management.
- Alpaca historical daily bars.
- Optional hourly bars through Alpaca on demand.
- Dataset cache policy by symbol universe, timeframe, date range, feed, and adjustment setting.
- CSV upload staging.
- Dataset normalization.
- Data completeness checks.
- Account-scoped datasets and private custom universes.

### AI Artifact Service

- Strategy proposal generation.
- Strategy spec generation.
- Risk memo generation.
- Backtest interpretation generation.
- Connector plan generation.
- Prompt/model/response storage.
- `platform_account_id`, creator user, and creator profile type storage.

AI can generate artifacts, but cannot directly place orders, change risk limits, or deploy code.

### Strategy Registry

- Strategy parent records.
- Immutable strategy versions.
- Structured parameters.
- Lifecycle states.
- Links to AI artifacts.
- Clone-to-new-version workflow.
- Account-scoped strategy ownership.

### Backtest Service

- Backtest job creation.
- Data availability validation.
- Metrics persistence.
- Trade/equity/drawdown storage.
- AI interpretation after deterministic results are stored.
- Account-scoped result comparison.

### Risk Engine

- Platform defaults.
- Platform-account-level limits.
- Connected-financial-account-level limits.
- Strategy-level limits.
- Deployment-level limits.
- Kill switch enforcement.
- Order-intent validation.
- Audit of every pass/fail result.

### Paper Execution Service

- Deployment configuration.
- Target weight calculation.
- Order-intent generation.
- Risk check before submission.
- Alpaca paper order submission.
- Order/fill tracking.
- Reconciliation.
- Pause/resume/stop.
- Enforcement that selected Alpaca paper accounts belong to the active platform account.

### Connector Lab

- Connector request workflow.
- AI-generated connector plan.
- Permission notes.
- Generated code artifact storage.
- Sandbox run without production secrets.
- Schema validation.
- Dataset promotion gate.

For MVP, do not let generated connector code run in the same container that has broker credentials.

### Ops And Audit

- Job status.
- Job logs.
- Alerts.
- Audit events.
- Kill switch state.
- Data/account freshness.
- Account access failure security events.

## Minimum Database Tables

Start with these data sets before adding lower-level detail.

Supabase-owned identity and account management:

- `users`
- `profiles`
- `platform_accounts`
- `platform_account_memberships`
- `account_admin_assignments`
- `account_switch_events`
- `user_settings`
- `platform_account_settings`

Postgres pod-owned trading and product data:

- `connected_financial_accounts`
- `account_connection_credentials`
- `account_snapshots`
- `positions`
- `orders`
- `fills`
- `data_sources`
- `symbol_universes`
- `quotes`
- `market_trends`
- `market_bars`
- `uploaded_files`
- `data_quality_checks`
- `ai_artifacts`
- `strategies`
- `strategy_versions`
- `strategy_lifecycle_events`
- `backtest_runs`
- `backtest_metrics`
- `backtest_trades`
- `backtest_equity_points`
- `optimization_runs`
- `deployments`
- `execution_runs`
- `order_intents`
- `risk_check_results`
- `reconciliation_runs`
- `job_runs`
- `audit_events`
- `alerts`
- `kill_switch_events`

Avoid over-normalizing early. Use JSONB for strategy parameters, AI artifacts, provider payload snapshots, and risk details where the shape will change frequently.

Every account-scoped table should include:

- `platform_account_id`
- `created_by_user_id`
- `updated_by_user_id`
- `created_at`
- `updated_at`

Sensitive action records should also include:

- `executed_by_user_id`
- `approved_by_user_id`
- `profile_type_at_action_time`
- `account_context_at_action_time`

## API Surface For MVP

Keep the API resource-oriented:

- `GET /me`
- `GET /me/profile`
- `GET /me/accounts`
- `POST /me/active-account`
- `GET /profiles/:userId`
- `PATCH /profiles/:userId`
- `GET /platform-accounts`
- `POST /platform-accounts`
- `GET /platform-accounts/:platformAccountId`
- `PATCH /platform-accounts/:platformAccountId`
- `GET /platform-accounts/:platformAccountId/users`
- `POST /platform-accounts/:platformAccountId/users`
- `PATCH /platform-accounts/:platformAccountId/users/:userId`
- `GET /platform-accounts/:platformAccountId/settings`
- `PATCH /platform-accounts/:platformAccountId/settings`
- `POST /accounts/:platformAccountId/connected-accounts/alpaca/connect`
- `GET /accounts/:platformAccountId/connected-accounts`
- `POST /accounts/:platformAccountId/connected-accounts/:connectedAccountId/sync`
- `GET /accounts/:platformAccountId/connected-accounts/:connectedAccountId/positions`
- `GET /accounts/:platformAccountId/connected-accounts/:connectedAccountId/orders`
- `POST /accounts/:platformAccountId/data/symbol-universes`
- `POST /accounts/:platformAccountId/data/ingestions/alpaca`
- `POST /accounts/:platformAccountId/data/uploads`
- `POST /accounts/:platformAccountId/ai/strategy-proposals`
- `POST /accounts/:platformAccountId/ai/strategy-specs`
- `POST /accounts/:platformAccountId/ai/backtest-analysis`
- `POST /accounts/:platformAccountId/ai/connector-plans`
- `GET /accounts/:platformAccountId/ai/artifacts`
- `POST /accounts/:platformAccountId/strategies`
- `GET /accounts/:platformAccountId/strategies`
- `POST /accounts/:platformAccountId/strategies/:strategyId/versions`
- `PATCH /accounts/:platformAccountId/strategy-versions/:versionId/state`
- `POST /accounts/:platformAccountId/backtests`
- `GET /accounts/:platformAccountId/backtests`
- `GET /accounts/:platformAccountId/backtests/:backtestId`
- `POST /accounts/:platformAccountId/optimization-runs`
- `POST /accounts/:platformAccountId/deployments/paper`
- `POST /accounts/:platformAccountId/deployments/:deploymentId/rebalance-preview`
- `POST /accounts/:platformAccountId/deployments/:deploymentId/run-paper-rebalance`
- `POST /accounts/:platformAccountId/deployments/:deploymentId/pause`
- `POST /accounts/:platformAccountId/deployments/:deploymentId/resume`
- `POST /accounts/:platformAccountId/risk/check-order-intents`
- `GET /accounts/:platformAccountId/risk/settings`
- `PATCH /accounts/:platformAccountId/risk/settings`
- `GET /accounts/:platformAccountId/jobs`
- `GET /accounts/:platformAccountId/alerts`
- `GET /accounts/:platformAccountId/audit-events`
- `POST /kill-switch/activate`
- `POST /kill-switch/deactivate`

## Critical Guardrails

Hard MVP rules:

- Account isolation is mandatory.
- All account-scoped records carry `platform_account_id`.
- Admin account switching must be explicit and audited.
- Regular users cannot switch platform accounts.
- Backend account authorization is required even when the frontend hides controls.
- AI can propose but cannot trade.
- Generated code cannot access broker credentials.
- Backtests must use deterministic backend code.
- Deployed strategy versions are immutable.
- Live trading disabled by default.
- Kill switch checked before all order submission.
- Paper order submission requires a completed backtest and passed risk check.
- Stale account data blocks order generation/submission.
- Margin, shorting, options, and autonomous live execution are out of scope.
- Every important action writes an audit event with user, profile type, and platform account context.

## Release Slices

### Slice 1: Foundation And Access Model

- Monorepo setup.
- Docker Compose for Postgres, Redis, API, worker.
- Doppler project/config setup for `dev`, `staging`, and `prod`.
- GitHub Actions CI workflow for lint, tests, and build validation.
- GitHub Actions Docker image workflow for API and worker images.
- GitHub Container Registry publishing.
- GitHub Actions deploy workflow for the VPS.
- Vercel web deployment.
- Supabase Auth integration.
- Local user mapping.
- Profile model.
- Platform account model.
- Platform account memberships.
- Admin Profile and Regular User Profile.
- Admin account switcher.
- Account-scoped backend authorization.
- Audit events.
- Job framework.
- Admin settings and kill switch.

Outcome: users can log in, load the correct profile type, and access only authorized platform accounts.

### Slice 2: Connected Accounts And Dashboard

- Alpaca paper connection.
- Alpaca live read-only connection.
- Encrypted credentials.
- Account sync job.
- Balances, positions, orders.
- Account snapshots.
- Manual CSV account snapshot upload.
- Platform account dashboard.
- Connected financial account dashboard.

Outcome: users can view account-scoped connected financial accounts, positions, balances, and sync status.

### Slice 3: Data And Strategies

- Data source registry.
- Symbol universes.
- Alpaca historical daily bars.
- Optional Alpaca hourly bars with on-demand fetch and selective caching.
- CSV dataset upload and normalization.
- Strategy registry.
- Immutable strategy versions.

Outcome: users can define data universes and create versioned strategies within an account context.

### Slice 4: AI Foundry

- AI prompt workspace.
- Strategy proposal generation.
- Structured strategy spec generation.
- Risk memo generation.
- AI artifact registry.
- Save artifact as strategy draft.

Outcome: user can go from prompt to auditable strategy draft.

### Slice 5: Backtesting

- Backtest configuration UI.
- Backtest worker.
- Deterministic metrics.
- Trades, equity curve, drawdown curve.
- AI interpretation.
- Comparison table.

Outcome: user can test and compare strategy versions within one platform account.

### Slice 6: Paper Deployment

- Paper deployment workflow.
- Rebalance preview.
- Order intents.
- Risk checks.
- Alpaca paper order submission.
- Order/fill tracking.
- Reconciliation.
- Pause/resume/stop.

Outcome: user can paper-trade approved strategies with account-scoped auditability.

### Slice 7: Optimizer And Connector Lab

- Portfolio optimization runs.
- Current vs target allocation.
- Order-intent preview.
- Connector request workflow.
- AI connector plan.
- Sandbox sample validation.

Outcome: user can generate allocation recommendations and safely explore new data sources.

## MVP Cut Recommendations

To reduce cost and delivery time:

- Start with daily bars only.
- If hourly bars are needed, fetch from Alpaca on demand and cache selectively instead of bulk-loading broad history.
- Start with one broker: Alpaca.
- Start with paper trading only.
- Start with email/password or magic-link internal auth; keep SSO-ready mapping.
- Start with one worker container and multiple queues.
- Start with one 16 GB RAM / 100 GB storage VPS for API, worker, Redis, and Postgres.
- Use a 200 GB VPS only if hourly data will be cached locally; still keep large artifacts and backups off-box.
- Start with Cloudflare in front of the Vercel frontend and VPS-hosted API.
- Start with GitHub Container Registry instead of adding a separate paid container registry.
- Start with one GitHub Actions deployment path to one VPS; add blue/green or multi-region deployment later.
- Start with Doppler for app secrets, but keep GitHub Actions deploy credentials limited to CI/deploy mechanics.
- Start with two profile types only: `admin` and `regular_user`.
- Start with account-scoped workflows only; no cross-account comparison, strategy pooling, or optimization.
- Start with JSONB for evolving strategy and artifact payloads.
- Start with object storage only for large artifacts, not every small result.
- Defer broad intraday data warehousing, Monte Carlo, parameter sweeps, walk-forward testing, and scheduled custom scrapers.
- Defer complex RBAC until there are more than two real permission groups.

## Main Risks

### Broker Credential Security

Broker keys must only exist in backend infrastructure. Encrypt credentials at rest with an application-managed key, and never return decrypted values to the UI.

### Duplicate Orders

Paper execution must be idempotent. Use unique idempotency keys per deployment, execution run, rebalance timestamp, and order intent.

### AI Overreach

AI output must stay as an artifact until reviewed and validated. AI cannot directly change strategy lifecycle state to deployable or submit orders.

### Data Quality

Backtests should refuse to run or clearly warn when data is incomplete, stale, too short, or inconsistent.

### Hourly Data Growth

Hourly candles multiply storage quickly compared with daily bars. Avoid bulk ingesting broad hourly history into local Postgres. Prefer Alpaca on-demand fetches plus selective caching, and store large reusable hourly extracts in object storage with metadata in Postgres.

### Self-Hosted Database Operations

Self-hosting Postgres lowers cost but creates backup and restore responsibility. MVP must include automated daily backups before any meaningful account or strategy data is stored.

### Single-Server Resource Saturation

The 16 GB / 100 GB VPS is enough for the MVP, but it is still a single shared resource for API, workers, Redis, and Postgres. Limit worker concurrency, keep large files in object storage, prune old Docker images, rotate logs, and alert on CPU, memory, disk, and database growth.

### Cross-Account Data Leakage

The updated requirements make tenant isolation a core product requirement. The API should require `platform_account_id` for account-scoped routes, validate membership server-side, and include account context in worker jobs so background processing cannot accidentally read or write across accounts.

### CI/CD Secret Exposure

GitHub Actions should not become the primary secret store. Keep application secrets in Doppler, use narrowly scoped Doppler service tokens, protect production deployment environments in GitHub, and avoid printing environment variables in build or deploy logs.

### Image Provenance And Rollback

Docker images should be tagged with immutable commit SHAs. The VPS deployment should record the deployed image tags and support rolling back to the previous API and worker image pair without rebuilding.

## Definition Of Done

The MVP is done when an admin user can:

1. Log in.
2. View the Admin Profile.
3. Select an assigned platform account.
4. Connect an Alpaca paper account under that platform account.
5. Ingest historical market data.
6. Ask AI to generate a strategy.
7. Review and save the strategy as an immutable account-scoped version.
8. Run a deterministic backtest.
9. Compare results within the selected account.
10. Approve paper deployment.
11. Preview order intents.
12. Pass risk checks.
13. Submit paper orders through Alpaca.
14. Monitor fills, reconciliation, and performance.
15. Review a complete audit trail for every major action.

A regular user flow is also required:

1. Log in.
2. View the Regular User Profile.
3. Automatically operate inside the assigned platform account.
4. Access only permitted account-scoped dashboards, strategies, data, jobs, and audit records.
5. Fail authorization checks when attempting to access another platform account.
