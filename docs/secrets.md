# Secrets

Doppler is the source of truth for application secrets. Application code reads normal environment variables; Doppler injects those variables at runtime with `doppler run`.

Do not store real values in `.env`, `.env.local`, GitHub Actions secrets, Docker Compose files, or committed examples. GitHub Actions should only keep narrowly scoped `DOPPLER_TOKEN` values when CI or deployment needs Doppler access.

The production deploy job runs in the repo's main CI/CD workflow on the self-hosted runner on the target server, so it does not require SSH deployment secrets such as `DEPLOY_HOST`, `DEPLOY_USER`, or `DEPLOY_SSH_KEY`.

The GitHub `production` environment must define a `DOPPLER_TOKEN` secret. Use a Doppler service token scoped to the `stakes` project and `prd` config, because the deploy workflow injects it into `doppler run --project stakes --config prd`.

## Doppler Configs

Use separate Doppler configs:

- `dev`
- `preview`
- `staging`
- `prod`

## Secret Inventory

Browser-safe values:

| Name | Used by | Notes |
| --- | --- | --- |
| `NEXT_PUBLIC_SUPABASE_URL` | Web | Public Supabase project URL. |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Web | Public Supabase anon key. |
| `NEXT_PUBLIC_API_BASE_URL` | Web | Public API base URL. |
| `NEXT_PUBLIC_LOCAL_API_AUTH_TOKEN` | Web | Local-only demo token matching `STAKES_LOCAL_AUTH_TOKEN` when Supabase is not configured. Do not use in production. |

Server-only values:

| Name | Used by | Notes |
| --- | --- | --- |
| `DATABASE_URL` | Local API, local migrations | Host-reachable database URL for local commands. |
| `DATABASE_MIGRATION_URL` | Local migrations | Elevated migration URL. Required for Alembic commands; never falls back to `DATABASE_URL`. |
| `DOCKER_DATABASE_URL` | Docker API, Docker worker, Docker migrations | Container-reachable database URL, usually with host `postgres`. |
| `DOCKER_DATABASE_MIGRATION_URL` | Docker migrations | Elevated URL required only for one-off migration containers and restore operations. |
| `API_HOSTNAME` | Caddy, production smoke checks | Public API hostname without a scheme, for example `api.example.com`. Required in production. |
| `POSTGRES_DB` | Postgres container, backup scripts | Database name. |
| `POSTGRES_MIGRATION_USER` | Production Postgres container, migrations, restore scripts | Elevated database role used only by migration and restore operations. |
| `POSTGRES_MIGRATION_PASSWORD` | Production Postgres container | Backend only. Use a real production value in Doppler. |
| `POSTGRES_APP_USER` | Production Postgres bootstrap, API, worker | Least-privilege runtime database role. |
| `POSTGRES_APP_PASSWORD` | Production Postgres bootstrap | Backend only. Use a real production value in Doppler. |
| `POSTGRES_BACKUP_DIR` | Deploy, backup scripts | Server-local backup directory. Sync this off-box separately. |
| `POSTGRES_BACKUP_RETENTION_DAYS` | Backup scripts | Local backup cleanup window. |
| `REDIS_BACKUP_DIR` | Deploy, backup scripts | Server-local Redis RDB backup directory. Sync it off-box with the Postgres backups. |
| `REDIS_BACKUP_RETENTION_DAYS` | Redis backup script | Local Redis backup cleanup window. |
| `REDIS_URL` | API, worker | Container-reachable Redis URL for Compose, usually with host `redis`; host-run local processes should use `localhost`. |
| `STAKES_AUTH_MODE` | API | Use `supabase` in shared/prod environments. `local` is only for local tests and demos. |
| `STAKES_LOCAL_AUTH_TOKEN` | API | Local-only bearer token when `STAKES_AUTH_MODE=local`. Do not use in production. |
| `SUPABASE_URL` | API | Supabase project URL used to validate bearer tokens server-side. |
| `SUPABASE_PUBLISHABLE_KEY` | API | Supabase publishable or anon key used only for Auth `/user` token verification. |
| `SUPABASE_AUTH_TIMEOUT_SECONDS` | API | Optional Supabase Auth validation timeout. Defaults to `5`. |
| `SUPABASE_SERVICE_ROLE_KEY` | API | Backend only. Never expose to the browser. |
| `STAKES_BROKER_OAUTH_STATE_SECRET` | API | HMAC secret for broker OAuth `state` values. Required in shared/prod environments before starting Schwab OAuth. |
| `SCHWAB_OAUTH_AUTHORIZE_URL` | API | Optional Schwab OAuth authorization endpoint override. Defaults to `https://api.schwabapi.com/v1/oauth/authorize`. |
| `SCHWAB_OAUTH_TOKEN_URL` | API | Optional Schwab OAuth token endpoint override. Defaults to `https://api.schwabapi.com/v1/oauth/token`. |
| `SCHWAB_TRADER_API_URL` | API | Optional Schwab Trader API base URL override. Defaults to `https://api.schwabapi.com/trader/v1`. |
| `SCHWAB_MARKET_DATA_API_URL` | API | Optional Schwab market data API base URL override. Defaults to `https://api.schwabapi.com/marketdata/v1`. |
| `SCHWAB_API_TIMEOUT_SECONDS` | API | Optional Schwab HTTP timeout. Defaults to `10`. |
| `SCHWAB_OAUTH_STATE_TTL_SECONDS` | API | Optional Schwab OAuth state TTL. Defaults to `600`. |
| `SCHWAB_OAUTH_EXCHANGE_TTL_SECONDS` | API | Optional TTL for short-lived server-side Schwab OAuth exchange tokens. Defaults to `600`. |
| `ALPACA_PAPER_API_KEY` | API, worker | Backend only. Paper Trading API key. |
| `ALPACA_PAPER_API_SECRET` | API, worker | Backend only. Paper Trading API secret. |
| `ALPACA_PAPER_API_URL` | API, worker | Paper Trading API URL, usually `https://paper-api.alpaca.markets`. |
| `ALPACA_REAL_API_KEY` | API, worker | Backend only. Live Trading API key. |
| `ALPACA_REAL_API_SECRET` | API, worker | Backend only. Live Trading API secret. |
| `ALPACA_REAL_API_URL` | API, worker | Live Trading API URL, usually `https://api.alpaca.markets`. |
| `ALPACA_MARKET_DATA_API_KEY` | API, worker | Backend only. Market-data provider key used by configured backtests and daily market-data ingestion. Keep separate from paper and live trading credentials. |
| `ALPACA_MARKET_DATA_API_SECRET` | API, worker | Backend only. Market-data provider secret used by configured backtests and daily market-data ingestion. |
| `ALPACA_MARKET_DATA_API_URL` | API, worker | Market Data API URL, usually `https://data.alpaca.markets`. |
| `ALPACA_MARKET_DATA_FEED` | API, worker | Non-secret. Bars feed, `iex` (default) or `sip`. Recorded on every stored indicator row. |
| `STAKES_MARKET_DATA_PLATFORM_ACCOUNT_ID` | Worker | Non-secret. Platform account that owns the shared daily `data_ingestion` jobs in `worker_jobs`. The worker does not schedule ingestion when unset. Indicator rows themselves are shared and stored with a null `platform_account_id`. |
| `STAKES_MARKET_DATA_UNIVERSE_ID` | Worker | Non-secret. Universe ingested after each session. Defaults to `platform_default`. |
| `STAKES_MARKET_DATA_INGESTION_DELAY_MINUTES` | Worker | Non-secret. Minutes after the session close before ingestion runs. Defaults to `30`. |
| `STAKES_PRE_OPEN_MAX_QUOTE_AGE_MINUTES` | Worker | Non-secret. Oldest latest-quote age, in minutes, that the 09:00 ET pre-open plan check accepts; older quotes are skipped as `QUOTE_STALE`. Positive integer. Defaults to `30`. |
| `STAKES_ENVIRONMENT` | API, worker | Runtime environment. Use `local` or `test` only for local demo fixtures; shared, staging, and production use their real storage and providers. |
| `STAKES_DEMO_MODE` | API, worker | Explicit demo switch. Fixtures require `true` together with a local/test environment and local/test auth mode. |
| `ALPACA_REQUEST_TIMEOUT_SECONDS` | API | Optional Alpaca HTTP timeout. Defaults to `10`. |
| `LEAN_WORKSPACE_ROOT` | API, worker | Shared local LEAN artifact workspace. Defaults to `/var/lib/stakes/lean`. |
| `OPENAI_API_KEY` | Worker | Backend only. Used only by the worker's `ai_generation` explanation job, and only when `STAKES_AI_EXPLANATIONS_ENABLED=true`. When it is missing, the explanation role reports `AI_EXPLANATION_NOT_CONFIGURED`, the template thesis text stays, and no provider call is made. Never logged or stored; AI artifacts keep prompt and input hashes, not provider payloads. |
| `STAKES_AI_EXPLANATIONS_ENABLED` | API, worker | Non-secret kill switch. Defaults to `false`. When `true`, the worker (queued trade calls) and the API (sync trade calls) enqueue one `ai_generation` explanation job per persisted call with request key `<platform_account_id>:explain:<run_id>`. The explanation never blocks the call result and cannot change levels, labels, or the call. |
| `STAKES_AI_MODEL` | Worker | Non-secret. Model name for explanations (e.g. `gpt-4o-mini`). Required when `STAKES_AI_EXPLANATIONS_ENABLED` is `true`; when empty, no provider call happens and the explanation role reports `AI_MODEL_NOT_CONFIGURED`. |
| `STAKES_AI_REQUEST_TIMEOUT_SECONDS` | Worker | Non-secret. Per-call provider timeout. Defaults to `30`; timeouts retry through the worker's `WORKER_MAX_ATTEMPTS` and then keep the template text. |
| `OBJECT_STORAGE_ENDPOINT` | API, worker | R2/S3/MinIO endpoint. |
| `OBJECT_STORAGE_BUCKET` | API, worker | Usually non-secret. |
| `OBJECT_STORAGE_ACCESS_KEY_ID` | API, worker | Backend only. |
| `OBJECT_STORAGE_SECRET_ACCESS_KEY` | API, worker | Backend only. |
| `CREDENTIAL_ENCRYPTION_KEY` | API, worker | Backend only. Required before storing broker credentials. |

## Notification Settings

Keep notification delivery disabled until the SMTP provider, sending domain,
unsubscribe secret, and postal address are configured. The default is
`NOTIFICATIONS_EMAIL_ENABLED=false` with the console provider.

| Name | Used by | Notes |
| --- | --- | --- |
| `NOTIFICATIONS_EMAIL_ENABLED` | Worker | Kill switch. Defaults to `false`. |
| `NOTIFICATIONS_EMAIL_PROVIDER` | Worker | `console` for safe local work or `smtp` for a provider. |
| `NOTIFICATIONS_SMTP_HOST`, `NOTIFICATIONS_SMTP_PORT` | Worker | SMTP host and port. SMTP uses port `587` in production. |
| `NOTIFICATIONS_SMTP_USERNAME`, `NOTIFICATIONS_SMTP_PASSWORD` | Worker | SMTP credentials. Keep both in Doppler. |
| `NOTIFICATIONS_EMAIL_FROM`, `NOTIFICATIONS_REPLY_TO` | Worker | Sender identity. The reply-to address is optional. |
| `NOTIFICATIONS_SES_SNS_TOPIC_ARN` | API | Expected SNS topic ARN for signed SES bounce and complaint feedback. Required before exposing the SES webhook. |
| `NOTIFICATIONS_UNSUBSCRIBE_SECRETS` | API, worker | Ordered `kid:secret` entries used to sign unsubscribe, confirmation, and undo tokens. |
| `NOTIFICATIONS_PUBLIC_API_BASE_URL`, `NOTIFICATIONS_WEB_BASE_URL` | API, worker | Public origins for one-click and browser links. |
| `NOTIFICATIONS_POSTAL_ADDRESS`, `NOTIFICATIONS_LOGO_URL` | API, worker | Footer identity values. The postal address is required before list mail is enabled. |
| `TURNSTILE_SECRET_KEY` | API | Server-side Turnstile verification key. |
| `NEXT_PUBLIC_TURNSTILE_SITE_KEY` | Web | Browser-safe Turnstile site key. |
| `NOTIFICATIONS_ENFORCE_JURISDICTION_RULES` | Worker | Defaults to `false`; compliance fields are recorded but do not block delivery until enabled. |
| `NOTIFICATIONS_CONSENT_PROOF_RETENTION_DAYS` | Worker | Optional retention window for purgeable consent proof. |

## Local Commands

```sh
doppler setup
doppler run -- pnpm dev
doppler run -- docker compose -f infra/docker-compose.yml up api worker
```

For local work that does not touch integrations, the defaults in application config and `.env.example` are enough.

Production deploys default to `DOPPLER_PROJECT=stakes` and `DOPPLER_CONFIG=prd` in `infra/scripts/deploy.sh`. Override those environment variables only when intentionally deploying another project or config.

## Alpaca Notes

Alpaca paper and live accounts have separate credentials. Do not use live credentials against the paper API or paper credentials against the live API.

The API and worker use these Doppler names:

```text
ALPACA_PAPER_API_KEY
ALPACA_PAPER_API_SECRET
ALPACA_PAPER_API_URL
ALPACA_REAL_API_KEY
ALPACA_REAL_API_SECRET
ALPACA_REAL_API_URL
ALPACA_MARKET_DATA_API_KEY
ALPACA_MARKET_DATA_API_SECRET
ALPACA_MARKET_DATA_API_URL
```

Requests are authenticated with Alpaca's documented legacy headers:

```text
APCA-API-KEY-ID
APCA-API-SECRET-KEY
```

When paper credentials are configured, the API calls Alpaca paper trading endpoints for account snapshots, positions, asset validation, paper order submission, and order reconciliation. Configured backtests use the separate market-data credentials and fail closed if they are missing. Static demo data requires `STAKES_DEMO_MODE=true`, `STAKES_ENVIRONMENT=local` or `test`, and `STAKES_AUTH_MODE=local` or `test`; shared, staging, and production cannot select fixtures.

Backtests use the configured Alpaca market-data endpoint with paper credentials and fail closed when credentials, the endpoint, coverage, or normalized OHLCV data is invalid. The backtest evidence records the provider, request range, timeframe, adjustment, source metadata, and content hash needed for replay.

Use `/health/ready` to verify Doppler injection without exposing secret values. The readiness response lists missing secret names, for example `ALPACA_PAPER_API_KEY`, but never returns secret contents.
