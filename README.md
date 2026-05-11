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

## Secrets

Doppler is the source of truth for runtime secrets. `.env.example` contains only safe local defaults and required public browser config names. Do not keep Alpaca, Supabase service-role, AI-provider, object-storage, database production, or encryption secrets in local `.env` files.

See [docs/secrets.md](/Users/vinod.valluri/Projects/stakes/docs/secrets.md) for the Doppler secret inventory.
