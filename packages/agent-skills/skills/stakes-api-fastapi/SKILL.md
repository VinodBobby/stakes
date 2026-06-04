---
name: stakes-api-fastapi
description: Use when working on the Stakes FastAPI service in apps/api, API routes, request/response schemas, Supabase auth validation, RBAC, account-scoped authorization, Alembic migrations, Postgres persistence, broker credential flows, paper orders, audit events, or backend readiness checks.
metadata:
  owner: stakes
  version: "0.1.0"
---

# Stakes API FastAPI

## Scope

Use this for `apps/api` changes. The service uses FastAPI, Pydantic response/request models, Alembic, psycopg, Supabase auth/profile integration, account-scoped RBAC dependencies, and stdlib `unittest`.

## External Skill Fit

There is no FastAPI-authoritative public skill equivalent to Vercel's Next.js skills. If external skills are installed, use them selectively:

- `fastapi-router-py` is useful for general FastAPI route shape, response models, auth dependencies, and HTTP status codes, but its file paths and templates do not match this repo.
- Community FastAPI/Python backend skills can be useful for generic Pydantic and async guidance, but they must defer to this repo's existing modules, tests, auth model, and migration setup.
- Existing Supabase and Supabase/Postgres skills are relevant for Supabase auth, RLS, Vault-backed credential storage, Postgres schema, indexing, and query performance.

## Stakes Rules

- Keep `app.main` route behavior consistent with existing dependency constants such as `ACCOUNT_READ_DEPENDENCIES` and role-specific guards.
- Do not bypass `require_authenticated_request`, account access checks, or RBAC dependencies for application routes.
- Keep broker credentials server-side. Return metadata and safe status only.
- Preserve paper/real/market-data credential separation and do not enable live-money behavior by default.
- Persist user-visible sensitive operations through audit events where existing flows do so.
- Prefer explicit Pydantic request/response models from `app.schemas`; update tests when payload shapes change.
- Add Alembic migrations for application database schema changes under `apps/api/migrations`.
- Use Supabase migrations only for Supabase-owned auth/profile/broker credential storage schema.

## Verification

Run focused API checks:

```sh
make lint-python
cd apps/api && STAKES_AUTH_MODE=local STAKES_LOCAL_AUTH_TOKEN=local-test-token ../../.venv/bin/python -m unittest discover -s tests
```

Run broader checks when changing contracts, shared behavior, or cross-service flows:

```sh
pnpm lint
pnpm test
```
