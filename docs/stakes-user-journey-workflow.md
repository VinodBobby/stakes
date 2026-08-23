---
title: Stakes - Current User Journey and Workflow
type: architecture
status: current-code
updated: 2026-08-18
---

# Stakes: current user journey and workflow

> [!info] Scope
> This document describes the workflow implemented or represented by the current repository. It is an Obsidian-ready Markdown note. Mermaid diagrams render in Obsidian when Mermaid support is enabled.

> [!warning] Current-state boundary
> The product has a complete workflow shape, but not every step is wired end to end. Broker connection, validation, sync, session loading, account loading, and strategy creation are wired. Backtest submission, order-preview submission, paper-order approval, and several deployment actions are still scaffolded or read-only in the web UI.

## First stock trading desk acceptance journey

This is the first vertical slice for stock and cash workflows. It is the
acceptance boundary for the current product, not a license to enable live
execution.

### Scope and provider decision

- Charles Schwab is the starting stock broker for account connection and
  read-only portfolio truth.
- Alpaca is the fallback provider for the same stock workflow and the paper
  execution path.
- Robinhood is outside this slice and is not a fallback.
- Crypto and prediction markets remain separate research lanes.
- Schwab is live-only in the current integration. Its route must be labeled
  `live / read-only`; no Schwab order is submitted by this journey.
- Manual or approved order actions use Alpaca `paper` until live gates pass.
  Mock and dry-run adapters are future test routes, not current broker routes.
  The selected environment must be visible at every action boundary.

### Journey checkpoints

| Checkpoint | Required behavior | Evidence to retain |
| --- | --- | --- |
| Connect | Connect one Schwab stock account through OAuth and select one discovered account hash. | Provider, account route, capability state, and safe connection status. |
| Review portfolio | Show cash, positions, total value, account identity, and stock/cash allocation. | Provider source, environment, request metadata, and last refresh time. |
| Review strategy | Show the selected strategy deployment, target, current performance, risk budget, and status. | Strategy and version identifiers, target values, risk policy, and freshness state. |
| Review recommendation | Show the bot or user recommendation with confidence, reason codes, data freshness, and risk-gate status. | Decision ID, confidence evidence, risk checks, and evaluated timestamp. |
| Confirm action | Require an explicit human confirmation before a manual trade or approved eligible action. | Actor, reason, confirmation time, selected environment, and linked preview. |
| Execute safely | Send only to Alpaca paper while live gates are incomplete; add mock or dry-run adapters only after they are implemented. | Client order ID, provider request metadata, environment, and audit event. |
| Reconcile | Show order status, fills, reconciliation state, and the resulting portfolio change or warning. | Order, fill, portfolio snapshot, source, refresh time, and unresolved exceptions. |

The table defines target behavior and evidence for the slice. It does not
claim that every checkpoint is wired in the current release. Current source and
refresh metadata is available at the snapshot level, while the approval
contract does not yet capture a human reason. Those gaps are follow-up work.

### Acceptance test

The intended acceptance journey is that an operator can connect one Schwab
stock account, confirm that the account is marked `live / read-only`, review its
normalized portfolio and source timestamps, review a stock/cash strategy
recommendation and its risk evidence, then approve an eligible action only
through Alpaca `paper`. Future mock or dry-run adapters may cover the same
action boundary after they are implemented. The intended journey then follows
the resulting order through status, fills, reconciliation, and portfolio
impact. A Schwab live order is never sent. A stale, partial, unreconciled,
kill-switched, or otherwise blocked state stops the action and leaves a visible
reason.

### Known limitations for this slice

- Schwab paper trading is unavailable, so Schwab is read-only for this journey.
- Schwab live order submission, cancellation, replacement, fill persistence,
  and reconciliation remain disabled until the live gates are implemented.
- The current web action controls remain scaffolded for backtest submission,
  order-preview submission, and paper-order approval. The current API
  reconciliation path updates order data but does not yet apply the resulting
  portfolio change.
- Provider source and refresh data are currently snapshot-level, and approval
  records do not yet include a human reason. The checkpoint evidence is a
  follow-up requirement for the completed journey.
- The API contracts and safety boundary above are the source of truth for the
  follow-up wiring work.

## 1. Product shape

Stakes is an internal, account-scoped stock/cash strategy platform.

- Supabase owns identity, profiles, platform accounts, memberships, and Vault-backed broker secrets.
- `apps/web` is the Next.js browser UI.
- `apps/api` is the FastAPI authorization and provider boundary.
- `apps/worker` consumes Redis jobs and runs background work.
- Postgres stores application trading state, jobs, audit events, and deployment state.
- Schwab is the starting live, read-only stock integration today.
- Alpaca is the fallback paper-trading and market-data provider.
- Robinhood Crypto has credential discovery and validation support, but no portfolio sync or execution path yet.

## 2. End-to-end journey

```mermaid
flowchart TD
  U["Internal user"] --> L["Sign in or create account"]
  L --> SA["Supabase Auth session"]
  SA --> AUTH["Bearer token to FastAPI"]
  AUTH --> CTX["Resolve profile and accessible platform accounts"]
  CTX --> AC["Select active platform account"]
  AC --> LOAD["Load account resources and readiness state"]

  LOAD --> B["Configure broker route"]
  B --> BV["Validate route"]
  BV --> SY["Sync balances and holdings"]
  SY --> PF["Portfolio and account readiness"]

  PF --> ST["Create or select strategy version"]
  ST --> AV["Validate assets and strategy rules"]
  AV --> BT["Run deterministic backtest"]
  BT --> EV["Review metrics, provider evidence, and comparisons"]
  EV --> CF["Review confidence evidence"]
  CF --> RG["Evaluate risk and kill-switch gates"]
  RG --> OP["Generate order preview"]
  OP --> HA["Human approval"]
  HA --> PO["Submit paper order"]
  PO --> RC["Reconcile provider status"]
  RC --> MON["Monitor jobs, alerts, audit, and provider requests"]

  B -. "Optional provider branches" .-> SCH["Schwab OAuth discovery"]
  B -. "Optional provider branches" .-> RH["Robinhood Crypto discovery"]
  LOAD -. "Separate research lane" .-> PM["Prediction-market research and gates"]

  subgraph Browser["apps/web"]
    L
    AC
    LOAD
    B
    PF
    ST
    EV
    CF
    OP
    HA
    MON
  end

  subgraph Backend["apps/api"]
    AUTH
    CTX
    BV
    SY
    AV
    RG
    PO
    RC
    PM
  end

  subgraph Runtime["Platform runtime"]
    REDIS["Redis queues"]
    WORKER["apps/worker"]
    DB["Postgres"]
    VAULT["Supabase Vault"]
    PROVIDER["Alpaca / Schwab / Robinhood"]
  end

  BT --> REDIS
  REDIS --> WORKER
  WORKER --> DB
  WORKER --> PROVIDER
  B --> VAULT
  BV --> PROVIDER
  SY --> PROVIDER
  SY --> DB
  PO --> PROVIDER
  RC --> DB
  RG --> DB
  MON --> DB
```

## 3. Detailed user steps

### Step 0 - Set up the platform

Before a user can complete the journey, configure the runtime.

| Area | Required setup | Current code location |
| --- | --- | --- |
| Node | Node 24 and pnpm 10.23.0 | `package.json` |
| Python | Python 3.12 and `.venv` | `Makefile` |
| Local services | Postgres 16 and Redis 7 | `infra/docker-compose.yml` |
| Web | `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_API_BASE_URL` | `.env.example`, `apps/web/lib/supabase.ts` |
| API auth | `STAKES_AUTH_MODE=supabase`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` | `apps/api/app/auth.py` |
| API secrets | Supabase service role, broker OAuth state secret, encryption and provider settings | `docs/secrets.md` |
| Worker | Redis, Postgres, Supabase service role, LEAN workspace, provider settings | `apps/worker/app/config.py` |
| Database | Run Alembic migrations and Supabase migrations | `apps/api/migrations`, `supabase/migrations` |
| Secrets | Doppler configs: `dev`, `preview`, `staging`, `prod` | `docs/secrets.md` |
| Production edge | Cloudflare, Vercel, server-side Docker, optional Caddy | `README.md`, `infra/` |

Local bootstrap:

```sh
pnpm install
make setup-python
docker compose -f infra/docker-compose.yml up -d postgres redis
make db-migrate
pnpm dev
```

For real integrations, use Doppler:

```sh
doppler setup
doppler run -- pnpm dev
doppler run -- docker compose -f infra/docker-compose.yml up api worker
```

Verify the runtime:

```sh
curl http://localhost:8000/health
curl http://localhost:8000/health/ready
docker compose -f infra/docker-compose.yml ps
bash infra/scripts/smoke-check.sh
```

`/health/ready` checks Postgres, Redis, and Alpaca paper configuration. Static Alpaca data can be used only for local demos with `STAKES_AUTH_MODE=local`, `STAKES_ENVIRONMENT=local`, and `STAKES_DEMO_MODE=true`.

### Step 1 - Authenticate

1. The user opens the Next.js app.
2. The login screen offers email/password, account creation, and Google OAuth.
3. Supabase returns a session and access token.
4. The app restores an existing session with `getSession()` and subscribes to auth state changes.
5. If Supabase is not configured, local development can use `NEXT_PUBLIC_LOCAL_API_AUTH_TOKEN`.
6. The app sends `Authorization: Bearer <token>` to the API.

Main calls:

- `GET /me`
- `GET /me/profile`
- `GET /me/accounts`

The API validates the token in `apps/api/app/auth.py`. Shared and production environments must use Supabase auth. Local token auth is for demos and tests only.

### Step 2 - Resolve profile and account context

The API resolves a profile and accessible platform accounts. A platform account is the internal workspace, not the external brokerage account.

- Admin users can access multiple platform accounts and switch context.
- Regular users are assigned one platform account.
- Account routes use `require_account_access`.
- Role-specific routes use `admin`, `strategy_author`, `reviewer`, `operator`, `trader_approver`, or `auditor` dependencies.

An admin switch calls:

```text
POST /me/active-account
```

The web app then loads the selected account and resets the active navigation to the portfolio dashboard.

### Step 3 - Load the account workspace

Once an account is selected, `apps/web/app/page.tsx` loads the account resources in parallel:

```text
GET /platform-accounts/{id}
GET /platform-accounts/{id}/users
GET /accounts/{id}/connected-accounts
GET /accounts/{id}/broker-credentials
GET /accounts/{id}/portfolio/current
GET /accounts/{id}/portfolio/snapshots
GET /accounts/{id}/strategies
GET /accounts/{id}/backtests
GET /accounts/{id}/trade-calls
GET /accounts/{id}/deployments
GET /accounts/{id}/jobs
GET /accounts/{id}/alerts
GET /accounts/{id}/risk-policy
GET /accounts/{id}/risk-checks
GET /accounts/{id}/provider-requests
GET /accounts/{id}/settings
GET /accounts/{id}/supported-strategy-symbols
GET /accounts/{id}/retention-policy
GET /accounts/{id}/paper-orders
GET /accounts/{id}/audit-events
```

The top-level readiness stepper then evaluates:

1. Account context.
2. Broker route.
3. Broker validation.
4. Synced balances.
5. Strategy validation.
6. Completed backtest.
7. Confidence threshold.
8. Risk gates.
9. Approved order preview.
10. Paper order submission.

### Step 4 - Configure a broker route

The browser reads provider capabilities from:

```text
GET /broker-integrations
```

The UI must use the returned capability list. It should not infer support from provider names.

#### Alpaca paper: fallback execution path

1. Create an Alpaca paper trading API key and secret.
2. In Stakes, choose Alpaca and the `paper` environment when the Schwab route
   is read-only or unavailable for the action.
3. Submit the route to `POST /accounts/{id}/connected-accounts/alpaca/connect`.
4. The API stores raw credentials in Supabase Vault through a service-role RPC.
5. The browser receives metadata only: provider, environment, nickname, masked key, status, and timestamps.
6. The new route starts as `pending_validation` and remains explicitly labeled
   as paper before it can be used for an order action.

The server must keep these values private:

```text
ALPACA_PAPER_API_KEY
ALPACA_PAPER_API_SECRET
ALPACA_PAPER_API_URL
ALPACA_REAL_API_KEY
ALPACA_REAL_API_SECRET
ALPACA_REAL_API_URL
ALPACA_MARKET_DATA_API_URL
```

Paper and real credentials must never be mixed. Live-money execution is not enabled by default.

#### Charles Schwab: OAuth and read-only sync path

1. Create an Individual Trader API app.
2. Enable Accounts and Trading Production.
3. Register the callback URL.
4. Configure `STAKES_BROKER_OAUTH_STATE_SECRET` and Schwab endpoint settings.
5. Start OAuth with `POST /accounts/{id}/connected-accounts/schwab/oauth/start`.
6. Redirect the user to Schwab.
7. Return the authorization code to the API.
8. Discover accounts with `POST /accounts/{id}/connected-accounts/schwab/oauth/discover`.
9. The API verifies signed state, exchanges the code server-side, calls `accountNumbers`, and returns masked account choices plus a short-lived opaque exchange token.
10. The user selects one or more account hashes and a default route.
11. Store the routes with `POST /accounts/{id}/connected-accounts/schwab/oauth/connect-discovered`.
12. Sync a selected route through the generic broker credential sync endpoint.

Schwab credentials and tokens must not reach the browser. Schwab order adapter primitives exist, but live strategy routing is disabled until the full safety and reconciliation path exists.

#### Robinhood Crypto: discovery and validation path

1. Generate an Ed25519 key pair.
2. Create a Robinhood Crypto API credential with the public key.
3. Discover accounts with `POST /accounts/{id}/connected-accounts/robinhood/discover`.
4. Select one or more discovered `account_number` values.
5. Store them with the batch connect endpoint.
6. Validate a stored route through `POST /accounts/{id}/broker-credentials/{credential_id}/validate`.

Crypto portfolio sync and execution are blocked because the current portfolio contract is stock/cash oriented and the provider execution adapter is not enabled.

### Step 5 - Validate and sync the route

For a stored route:

1. The user clicks Validate.
2. The API resolves secret material server-side.
3. The provider adapter performs the validation request.
4. The API records provider request metadata and validation state.
5. A valid route becomes `active` / `validated`.

Call `POST /accounts/{id}/broker-credentials/{credential_id}/validate`.

Then the user syncs balances with `POST /accounts/{id}/broker-credentials/{credential_id}/sync`.

The API returns a normalized `PortfolioSnapshot` with equity, cash, holdings, freshness, reconciliation status, warnings, and provider request metadata. Raw provider payloads are not returned or stored by the normal flow.

The route is ready for strategy and preview work only when the portfolio is fresh and reconciled, the correct provider/environment is selected, and the platform account kill switch is inactive.

### Step 6 - Review the portfolio

The user reviews:

- Total equity, stock value, cash, and allocation.
- Holdings and data freshness.
- Reconciliation state.
- Connected financial account status.
- Provider request evidence.
- Risk limits and minimum cash buffer.
- Alerts and failed jobs.

Relevant screens are Portfolio Management, Connected Accounts, Portfolio Snapshots, Provider Requests, and Risk Guardrails.

The current account examples include `Internal Strategy Lab` with an inactive kill switch and `ETF Rotation Desk` with an armed kill switch. An armed kill switch must pause or block execution-sensitive work.

### Step 7 - Create or select a strategy

The user can create a single-stock plus cash strategy or a two-stock relative-strength plus cash strategy.

The web calls `POST /accounts/{id}/strategies`.

The API validates:

- Symbol format and supported asset universe.
- Cash buffer and max stock allocation.
- Distinct symbols for two-stock strategies.
- Two-stock allocations summing to 100%.
- Target cash allocation meeting the cash buffer.
- Alpaca asset validation and tradability.

The response includes an immutable strategy version, rules, risk rules, asset validation, source (`AI_GENERATED` or `MANUAL`), and an initial confidence assessment.

The intended research sequence is:

```mermaid
flowchart LR
  INTAKE["Research intake"] --> DRAFT["AI proposal or manual draft"]
  DRAFT --> VERSION["Immutable strategy version"]
  VERSION --> ASSET["Asset validation"]
  ASSET --> DECISION["Current decision"]
  DECISION --> BACKTEST["Deterministic backtest"]
  BACKTEST --> SCORE["Evaluation scorecard"]
  SCORE --> CONF["Confidence history"]
  CONF --> COMPARE["Strategy comparison / leaderboard"]
```

### Step 8 - Run and review a backtest

The API exposes:

```text
POST /accounts/{id}/backtests
GET  /accounts/{id}/backtests
GET  /accounts/{id}/backtests/{backtest_id}
GET  /accounts/{id}/backtests/{backtest_id}/trades
GET  /accounts/{id}/backtests/{backtest_id}/equity-curve
GET  /accounts/{id}/strategy-comparisons
```

The intended run should capture the strategy and account context, resolve historical data, materialize reproducible LEAN inputs, run the worker job, persist metrics and evidence, and display results and warnings.

The worker has queue names for `backtest`, `data_ingestion`, `optimization`, and `strategy_validation`. The consumer provides idempotency locks, retries, dead-letter handling, and Postgres job state.

### Step 9 - Review confidence and risk

Confidence is evidence-based. The UI checks whether at least one strategy meets the account threshold. The API exposes confidence history and evaluation scorecards.

Risk checks include portfolio freshness, reconciliation, provider/environment, cash buffer, asset validation, strategy and decision status, no margin, no shorting, no options, paper-only execution, allocation limits, data freshness, and kill-switch state.

The preview builder in `apps/api/app/order_previews.py` returns one gate per category:

```text
decision, confidence, portfolio, account, cash, asset
```

Typical blockers are `PORTFOLIO_STATE_NOT_ELIGIBLE`, `ALPACA_PAPER_ACCOUNT_REQUIRED`, `CONFIDENCE_BELOW_PREVIEW_THRESHOLD`, `INSUFFICIENT_CASH_AFTER_BUFFER`, `ASSET_VALIDATION_BLOCKED`, and `KILL_SWITCH_ACTIVE`.

### Step 10 - Generate an order preview

The backend route is `POST /accounts/{id}/strategies/{strategy_id}/order-preview`.

The preview should show the preview ID, strategy/version, decision ID, connected account, symbol and side, notional, cash impact, projected allocation, all gate statuses, and rejection reasons.

Only an approved preview should proceed to human approval. A rejected preview has no submit action.

### Step 11 - Human approval and paper submission

The approval record should bind the preview ID, decision ID, strategy version ID, confidence snapshot ID, connected financial account ID, approver user ID, approval timestamp, client order ID, and explicit paper-only scope.

The API route is `POST /accounts/{id}/strategies/{strategy_id}/paper-orders`.

The API checks the kill switch, rebuilds the preview, rejects stale or mismatched preview IDs, requires an approved preview, uses an idempotent client order ID, submits through the Alpaca paper gateway, persists the order and provider metadata, and records `paper_order.submitted` in the audit trail.

Live-money order submission is intentionally not part of this path.

### Step 12 - Reconcile and monitor

The user tracks orders with:

```text
GET  /accounts/{id}/paper-orders
GET  /accounts/{id}/paper-orders/{paper_order_id}
POST /accounts/{id}/paper-orders/{paper_order_id}/reconcile
```

```mermaid
stateDiagram-v2
  [*] --> PreviewRejected
  [*] --> PreviewApproved
  PreviewRejected --> PreviewApproved: gates pass
  PreviewApproved --> AwaitingApproval
  AwaitingApproval --> Submitted: approver acknowledges
  Submitted --> Accepted
  Submitted --> Rejected
  Accepted --> PartiallyFilled
  Accepted --> Filled
  PartiallyFilled --> Filled
  Accepted --> Cancelled
  PartiallyFilled --> Cancelled
  Filled --> Reconciled
  Cancelled --> Reconciled
  Rejected --> Reconciled
```

Operations review covers jobs, alerts, audit events, provider requests, retention, and deployment state. The worker scheduler scans due deployments and enqueues account-scoped automation ticks. The worker checks the kill switch before `paper_execution` jobs.

## 4. Service and data flow

```mermaid
sequenceDiagram
  participant User
  participant Web as Next.js web
  participant Auth as Supabase Auth
  participant API as FastAPI API
  participant Vault as Supabase Vault
  participant Provider as Broker provider
  participant Redis
  participant Worker
  participant DB as Postgres

  User->>Web: Sign in
  Web->>Auth: Email/password or Google OAuth
  Auth-->>Web: Access token
  Web->>API: Bearer token + profile/account requests
  API->>Auth: Validate token
  API-->>Web: Profile and accessible accounts
  Web->>API: Connect broker credentials
  API->>Vault: Store secret material through service-role RPC
  API-->>Web: Safe credential metadata
  Web->>API: Validate or sync route
  API->>Vault: Resolve secret material server-side
  API->>Provider: Provider request
  Provider-->>API: Account, positions, or metadata
  API->>DB: Persist or return normalized state
  API-->>Web: Portfolio snapshot
  Web->>API: Create strategy, preview, or submit paper order
  API->>DB: Persist state and audit evidence where wired
  API->>Redis: Enqueue long-running job when queued path is used
  Redis-->>Worker: Job envelope
  Worker->>DB: Start, succeed, fail, or retry job
  Worker->>Provider: Background provider or execution work
  API-->>Web: Status, metrics, gates, or order state
```

## 5. Current UI coverage

| Journey area | Current state | Evidence |
| --- | --- | --- |
| Login and session restore | Wired | `apps/web/app/page.tsx`, `LoginScreen.tsx`, `apps/web/lib/supabase.ts` |
| Profile and account context | Wired | `/me`, `/me/profile`, `/me/accounts`, `/me/active-account` |
| Account-scoped authorization | Wired in API | `apps/api/app/auth.py`, `rbac.py`, `main.py` |
| Broker capability discovery | Wired | `GET /broker-integrations` |
| Alpaca connection | Wired | Connect, Vault RPC, metadata response |
| Schwab OAuth discovery | Wired | Start, discover, opaque exchange, batch connect |
| Robinhood discovery and validation | Partially wired | Discovery and credential routes exist; sync is disabled |
| Portfolio sync | Wired for registered adapters | Generic broker credential sync route |
| Strategy creation | Wired | Web builder calls `POST /strategies` |
| Strategy reads and comparison | Read path exists | API and research screens |
| Backtest submission | Backend route exists; web submit action is missing | `POST /backtests` exists, but `stakesApi` has no create method and Backtest Lab is read-only |
| Worker backtest execution | Skeleton | Queue names, consumer, job store, and LEAN helpers exist; default handler is generic |
| Order preview | Backend route exists; web screen computes local readiness | `POST /strategies/{id}/order-preview` exists; page does not call it |
| Paper approval | UI acknowledgment only | Approval button has no submit handler |
| Paper order submit | Backend route exists; web action is missing | `apps/api/app/paper_orders.py`, `main.py` |
| Reconciliation | Backend route and detail screen exist | `POST /paper-orders/{id}/reconcile` |
| Deployment create and automation | Backend and worker scheduler exist; UI action coverage is incomplete | `operations.py`, `automation/scheduler.py` |
| Audit and operations | Readiness and read views exist | Jobs, alerts, risk, provider requests, audit, retention screens |
| Prediction markets | Separate research and gating lane | Search, orderbook, watchlist, simulated previews, and explicitly blocked real-order gates |

## 6. Setup checklist by environment

### Local demo

- [ ] Node 24 and pnpm 10.23.0 installed.
- [ ] Python 3.12 installed.
- [ ] `pnpm install` completed.
- [ ] `make setup-python` completed.
- [ ] Postgres and Redis started with Docker Compose.
- [ ] Alembic migrations applied.
- [ ] `STAKES_AUTH_MODE=local` and matching local token configured.
- [ ] `STAKES_ENVIRONMENT=local` and `STAKES_DEMO_MODE=true` enabled if no Alpaca keys are available.
- [ ] API readiness returns `ok` or expected `degraded` static-data status.
- [ ] Web points to `http://localhost:8000`.

### Shared or staging

- [ ] Supabase Auth project configured.
- [ ] Supabase profile, account, membership, broker, Vault, RLS, and RPC migrations applied.
- [ ] API uses `STAKES_AUTH_MODE=supabase`.
- [ ] Supabase publishable key and service-role key are configured only in the correct runtimes.
- [ ] Doppler config is populated.
- [ ] Postgres and Redis are reachable from API and worker containers.
- [ ] Alpaca paper credentials are available, or static data is intentionally enabled for a non-trading environment.
- [ ] `CREDENTIAL_ENCRYPTION_KEY` is configured before storing broker credentials.
- [ ] `LEAN_WORKSPACE_ROOT` is mounted and writable by API/worker as required.
- [ ] `pnpm lint`, `pnpm test`, and `pnpm build` pass.

### Production

- [ ] Cloudflare routes the UI to Vercel and API to the server origin.
- [ ] Vercel receives only browser-safe `NEXT_PUBLIC_*` values.
- [ ] API and worker receive server-only secrets through Doppler.
- [ ] Postgres and Redis ports are not public.
- [ ] Postgres backup runs before every migration.
- [ ] Alembic migration runs before API/worker restart.
- [ ] API `/health/ready` and worker health checks pass.
- [ ] Autoheal and Docker restart policies are enabled.
- [ ] Paper execution is the only enabled execution mode.
- [ ] Live credentials are kept separate and live-money execution remains disabled.

## 7. Important safety rules

- Never send Supabase service-role, Vault, broker, AI, database, object-storage, or encryption secrets to browser code.
- Keep `paper`, `real`, and `market-data` credentials separate.
- Require an explicit platform-account context on every tenant-owned operation.
- Require role checks for broker changes, strategy authoring, review, operations, approval, and audit access.
- Keep the kill switch in every execution path, including worker `paper_execution` jobs.
- Treat order previews as short-lived evidence. Rebuild and validate them at submit time.
- Use idempotency keys and client order IDs for queue and order operations.
- Store provider request metadata and hashes, not raw provider payloads, unless a separate debug-retention policy explicitly allows it.
- Do not enable live-money execution until provider adapters, preview mapping, reconciliation, audit persistence, token rotation, and safety gates are complete.

## 8. Recommended implementation sequence for completing the journey

1. Add web API methods for backtest creation and paper-order submission.
2. Add a web action for order-preview creation and display the API response instead of only local derived readiness.
3. Wire approval acknowledgment to `POST /paper-orders` with the exact preview, decision, confidence, account, and approver IDs.
4. Refresh jobs, backtests, deployments, paper orders, and audit events after every mutation.
5. Connect backtest creation to a persisted worker job and LEAN result materialization.
6. Persist strategy versions and backtest records in the application database instead of returning sample data on the main read paths.
7. Persist portfolio snapshots for scheduled syncs and add a real Robinhood Crypto holding model before enabling crypto sync.
8. Add explicit deployment controls for pause, resume, schedule, caps, and kill-switch state.
9. Add end-to-end tests that cover the readiness stepper from account selection through paper-order reconciliation.

## 9. Source map

- `README.md` - architecture, local setup, deployment, and runtime responsibilities.
- `docs/mvp-architecture.md` - account model and target architecture.
- `docs/production-broker-integrations.md` - provider setup and current limitations.
- `docs/secrets.md` - secret inventory and Doppler configuration.
- `apps/web/app/page.tsx` - current UI state, readiness stepper, screens, and wired actions.
- `apps/web/lib/api.ts` - browser-to-API contract wrapper.
- `apps/api/app/main.py` - API routes and RBAC dependencies.
- `apps/api/app/auth.py` and `apps/api/app/rbac.py` - bearer auth and account roles.
- `apps/api/app/supabase_profiles.py` - profile and platform-account resolution.
- `apps/api/app/strategies.py` - strategy validation and version construction.
- `apps/api/app/order_previews.py` - order preview gates.
- `apps/api/app/paper_orders.py` - paper submission and reconciliation.
- `apps/api/app/operations.py` - jobs, risk, deployments, settings, retention, and provider requests.
- `apps/worker/app/consumer.py` and `apps/worker/app/jobs.py` - queue processing, retries, locks, and job contracts.
- `apps/worker/app/main.py` and `apps/worker/app/automation/scheduler.py` - worker loop and scheduled automation.
- `infra/docker-compose.yml` - local and server runtime services.
- `supabase/migrations/` - identity, memberships, broker credentials, Vault RPCs, RLS, and validation storage.
