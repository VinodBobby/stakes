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

## Review Checks

For changed API behavior, use `code-review` for the diff and apply the relevant checks below. Treat the existing auth dependencies, schemas, tests, and persistence patterns as authoritative; do not assume SQLAlchemy-specific session behavior.

- Trace each route's `Depends` chain and confirm account scope, role, and permission checks still apply to every read and write.
- Check request validation and response serialization at the Pydantic boundary, including that responses do not expose credentials or internal fields and that status/error behavior matches callers.
- In async routes and helpers, look for blocking I/O or sequential awaits that could be safely concurrent. Check database connection/transaction cleanup and query fan-out when a change loops over records.
- For SQL, subprocess, deserialization, URL-fetching, and filesystem changes, trace untrusted values to the sensitive operation and confirm the boundary is safe.
- Preserve audit events, paper/real/market-data separation, and fail-closed behavior around execution and readiness controls.

Do not run tests or static-analysis tools solely because a review checklist names them. Use repository checks when requested or when a specific result is needed to validate a finding.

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
