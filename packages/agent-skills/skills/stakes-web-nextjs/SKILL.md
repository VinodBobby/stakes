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

This app currently uses Next.js App Router, React 19, TypeScript, Supabase browser auth helpers, Zod contracts, and `lightweight-charts`. It does not currently use Tailwind, shadcn/ui, or a separate frontend test framework.

## Vercel Skills

Vercel's public skills are the right external rule source for this solution when installed:

- `next-best-practices` for App Router file conventions, RSC boundaries, route handlers, data patterns, async APIs, metadata, and error/not-found boundaries.
- `vercel-react-best-practices` for React/Next performance: waterfalls, bundle size, re-renders, serialization, and expensive client work.
- `vercel-composition-patterns` for component API design and refactoring components with growing prop surfaces.
- `next-cache-components` only when intentionally adopting Next.js cache components/PPR behavior. Do not apply Next.js 16 cache-component guidance unless the repo is upgraded and `next.config` enables it.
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

Run focused web checks:

```sh
pnpm --filter @stakes/web lint
pnpm --filter @stakes/web test
```

Run broader checks when changing shared contracts or cross-service behavior:

```sh
pnpm lint
pnpm test
```
