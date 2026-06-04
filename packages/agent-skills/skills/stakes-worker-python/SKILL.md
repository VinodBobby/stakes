---
name: stakes-worker-python
description: Use when working on the Stakes Python worker in apps/worker, Redis queue consumption, background jobs, scheduler ticks, job persistence, kill-switch enforcement, Alpaca worker calls, LEAN runtime/materializer/optimizer/results code, worker health checks, or worker tests.
metadata:
  owner: stakes
  version: "0.1.0"
---

# Stakes Worker Python

## Scope

Use this for `apps/worker` changes. The worker uses Redis queues, Postgres-backed job state, scheduler scans, kill-switch checks, Alpaca adapters, LEAN template/materialization/runtime/result handling, and stdlib `unittest`.

## External Skill Fit

There is no single public worker skill that matches this service. Redis official skills can help with generic Redis concepts if installed, but this repo's queue contract and idempotency patterns take precedence. Generic Python/FastAPI skills are not a good fit for worker changes unless the task touches shared Python style or HTTP clients.

## Stakes Rules

- Preserve account-scoped job behavior and existing queue names from `app.jobs`.
- Keep queue producer/consumer contracts compatible with the API when jobs are shared across services.
- Do not add long-running blocking behavior outside the worker loop's existing polling/scheduler structure unless the runtime model is intentionally changed.
- Keep kill-switch checks in execution paths that can place or reconcile orders.
- Keep Alpaca paper/real/market-data separation and static/offline test adapters where existing tests rely on them.
- For LEAN changes, keep generated strategy code reproducible and avoid introducing non-deterministic template output.
- Persist job status and errors consistently through `PostgresWorkerJobStore` where the existing flow expects it.

## Verification

Run focused worker checks:

```sh
make lint-python
cd apps/worker && ../../.venv/bin/python -m unittest discover -s tests
```

Run broader checks when changing shared API/worker contracts or persistence:

```sh
pnpm lint
pnpm test
```
