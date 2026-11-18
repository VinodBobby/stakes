# API Architecture

This diagram reflects the current implementation in `apps/api`. It expands on
the deployment overview in the repository README and shows the request path,
API layers, data stores, background processing, and external integrations.

## Components and services

```mermaid
flowchart TB
    Caller["Browser or API client"]
    Web["apps/web: Next.js UI"]
    Edge["Cloudflare: public edge"]
    Proxy["Caddy: server origin proxy"]

    Caller --> Edge
    Web --> Edge
    Edge --> Proxy

    subgraph ApiRuntime["apps/api"]
        direction TB
        API["Uvicorn and FastAPI"]
        Middleware["Middleware: CORS, request IDs, correlation IDs, contract-version checks, logging, error mapping"]
        Auth["Authentication: Supabase bearer token or scoped service key; local token in local development"]
        Access["Authorization: platform-account context, roles, and scopes"]
        Routers["Routers: identity and accounts; brokers and portfolio; strategies, scans, and backtests; execution, trade plans, and reposition proposals; prediction markets; notifications and subscriptions; operations and release controls"]
        Services["Domain services and provider adapters; shared runtime, market-signals, portfolio-rules, and notifications packages"]
        Docs["Built-in docs: Swagger UI /docs; OpenAPI /openapi.json; ReDoc /redoc"]

        API --> Middleware --> Auth --> Access --> Routers --> Services
        API --> Docs
    end

    Proxy --> API

    subgraph DataAndJobs["Data and background work"]
        direction TB
        Postgres["PostgreSQL: application state, audit records, notification outbox"]
        Redis["Redis Streams: asynchronous job queue"]
        Worker["apps/worker: background jobs and notification delivery"]
        Redis -->|"queued jobs"| Worker
        Postgres -->|"outbox work"| Worker
        Worker --> Postgres
    end

    subgraph ExternalServices["External services"]
        direction TB
        Supabase["Supabase: Auth, profiles and accounts, broker credential Vault RPCs"]
        Alpaca["Alpaca APIs: market data and paper trading"]
        OtherBrokers["Schwab OAuth and Robinhood Crypto account discovery"]
        SNS["Amazon SNS: signed SES delivery-feedback callback"]
        Mail["Configured SMTP mail relay"]
        AI["AI provider"]
    end

    Auth -->|"session validation"| Supabase
    Services -->|"profile, account, and credential operations"| Supabase
    Services --> Postgres
    Services --> Redis
    Services -->|"quotes, history, accounts, orders"| Alpaca
    Services --> OtherBrokers
    SNS -->|"delivery feedback webhook"| API
    Worker --> Alpaca
    Worker --> Mail
    Worker --> AI
```

The router list corresponds to modules under `apps/api/app/routes`. The
`/health` and `/health/ready` endpoints are registered directly on the FastAPI
application; readiness checks PostgreSQL, Redis, and Alpaca paper configuration.

The API stores application data in PostgreSQL and uses Supabase for identity,
account/profile operations, and broker-credential Vault calls. Redis carries
asynchronous work to the worker. The worker is included here to show where
queued explanations and notification delivery continue after the API request.

## Swagger and OpenAPI

Swagger is implemented through FastAPI's built-in documentation support:

- Swagger UI: `/docs`
- OpenAPI JSON: `/openapi.json`
- ReDoc: `/redoc`

The schema is generated from the current route declarations, tags, and request
and response models; there is no separate hand-maintained Swagger file. These
documentation paths are public. Application routes use the authentication and
authorization layers shown above.

The API reads `Authorization` through a request dependency instead of declaring
a standard FastAPI HTTP Bearer security scheme. As a result, the docs are
available, but the usual shared **Authorize** control for bearer tokens is not
configured; callers can still provide the `Authorization` header on requests.
