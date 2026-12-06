---
name: stakes-web-nextjs
description: Use when working on the Stakes Next.js app in apps/web, React components, App Router pages, frontend API calls, Vercel deployment behavior, browser-safe Supabase usage, shared TypeScript contracts, chart components, or frontend verification.
metadata:
  owner: stakes
  version: "0.1.0"
---

# Stakes Web Next.js

## Scope

Use this for `apps/web` and `packages/contracts` changes that affect the browser UI.

This app uses the Next.js App Router, React, TypeScript, Supabase browser auth helpers, Zod contracts, and `lightweight-charts`. It does not use Tailwind, shadcn/ui, or a separate frontend test framework.

## Framework and Runtime Guidance

- Check the installed framework's bundled documentation when it is available (for example, under `node_modules/next/dist/docs/`). Follow the APIs and behavior documented for the installed package rather than assuming a fixed major or minor version.
- Apply optional framework features only when the installed package and active configuration support them. For caching, partial prerendering, runtime introspection, or bundle analysis, inspect the actual config and available tools first.
- Do not make a framework upgrade a prerequisite for code review or routine preview verification. If a preferred runtime capability is unavailable, use the existing project checks and available browser tooling, then state the specific verification limit.

## Vercel Skills

Use the vendored `vercel-react-best-practices` skill for React performance review. Vercel's other public skills are useful additional references when installed:

- `next-best-practices` for App Router file conventions, RSC boundaries, route handlers, data patterns, async APIs, metadata, and error/not-found boundaries.
- `vercel-composition-patterns` for component API design and refactoring components with growing prop surfaces.
- Cache Components and partial-prerendering guidance only when intentionally adopting those features and the installed framework/configuration supports them.
- `deploy-to-vercel` only for Vercel deployment/env/preview work.
- `turborepo` only if the monorepo adopts Turbo task orchestration.

Do not install or apply unrelated UI library skills unless that library is actually added to the app.

## Stakes Rules

- Keep browser code free of service-role, broker, AI-provider, database, object-storage, and encryption secrets.
- Use `NEXT_PUBLIC_*` only for values that are safe to expose to the browser.
- Keep Alpaca and other broker calls behind the API; the web app should call Stakes API endpoints.
- Update `packages/contracts` when API/UI payload shapes change and reuse existing Zod schemas where possible.
- Prefer existing screen/component/chart patterns before adding abstractions or dependencies.
- Treat UI changes as operational tooling, not a marketing site: dense, scannable, predictable, and safe for repeated use.

## Verification

Use the checks supported by the current workspace and requested scope. Prefer focused web checks:

```sh
pnpm --filter @stakes/web lint
pnpm --filter @stakes/web test
```

Run broader checks when changing shared contracts or cross-service behavior:

```sh
pnpm lint
pnpm test
```
