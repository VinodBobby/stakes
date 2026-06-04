---
name: stakes-platform
description: Use when working in the Stakes monorepo, especially tasks touching the Next.js web app, FastAPI API, worker jobs, Supabase auth, Postgres persistence, Redis queues, Alpaca broker integrations, LEAN backtests, deployment, secrets, audit events, or trading safety controls.
metadata:
  owner: stakes
  version: "0.1.0"
---

# Stakes Platform

## Start Here

Use the more specific Stakes skills when the task fits:

- `stakes-web-nextjs` for `apps/web`, Next.js, React, Vercel deployment, browser API calls, and shared TypeScript contracts
- `stakes-api-fastapi` for `apps/api`, FastAPI routes, auth, RBAC, Alembic migrations, persistence, broker integrations, and audit events
- `stakes-worker-python` for `apps/worker`, Redis queue consumers, scheduler behavior, job handlers, LEAN runtime/materialization, and kill-switch checks

Before changing behavior, read the nearby code and the relevant docs:

- `README.md` for service boundaries, local setup, verification, and runtime responsibilities
- `docs/mvp-architecture.md` for the broader architecture
- `docs/production-broker-integrations.md` for broker setup and live-trading limitations
- `docs/database-operations.md` for migration and backup expectations
- `docs/secrets.md` before touching runtime configuration or environment variables

Keep changes narrow. Prefer existing patterns, validators, tests, and service boundaries.

## Service Boundaries

- `apps/web` is the browser UI. It may use only browser-safe `NEXT_PUBLIC_*` configuration and should call the backend for broker, account, backtest, and execution workflows.
- `apps/api` is the backend boundary. It validates identity, enforces account context, owns API-facing authorization, queues long-running work, persists audit records, and keeps service-role, broker, AI, database, and encryption secrets server-side.
- `apps/worker` handles account-scoped background jobs through Redis and persists state/results in Postgres.
- `packages/contracts` contains shared TypeScript and Zod contracts. Update contracts when API/UI payload shapes change.
- `supabase/migrations` owns Supabase-side auth/profile/broker credential storage changes. `apps/api/migrations` owns the application Postgres schema managed by Alembic.

## Trading Safety

- Do not expose Alpaca, Supabase service-role, AI-provider, object-storage, database production, or encryption secrets to browser code.
- Preserve the separation between `paper`, `real`, and `market-data` broker credentials.
- Do not enable live-money trading by default. New live execution paths need explicit backend adapters, audit events, kill-switch behavior, tests, and clear environment gating.
- Keep static/offline adapters available for tests and local demos when existing code supports them.

## Implementation Patterns

- Python services use FastAPI-style modules, stdlib `unittest`, and `ruff`; do not introduce a new test framework casually.
- Frontend code uses Next.js App Router, React, TypeScript, shared contracts, and existing chart/component patterns.
- Prefer explicit request/response validation at service boundaries.
- For queue or job changes, update both producer and consumer behavior and include account-scoped idempotency where the existing code expects it.
- For persistence changes, add migrations and tests that cover schema expectations and fallback behavior.

## Verification

Run the narrowest relevant checks first, then broader checks when the change touches shared behavior:

```sh
pnpm --filter @stakes/web lint
pnpm --filter @stakes/web test
make lint-python
make test-python
pnpm lint
pnpm test
```

For API unit tests that require local auth mode, follow the Makefile pattern:

```sh
cd apps/api && STAKES_AUTH_MODE=local STAKES_LOCAL_AUTH_TOKEN=local-test-token ../../.venv/bin/python -m unittest discover -s tests
```
