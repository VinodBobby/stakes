# Security Policy

> **Maintainer follow-up:** confirm the contact below is monitored for security reports.

## Supported code

Stakes is a continuously deployed monorepo and does not currently define product releases through package version fields or tagged release branches. The maintained source line is [`main`](https://github.com/VinodBobby/stakes/tree/main); when reporting an issue, include the production deployment or commit SHA affected when known. Security fixes are prepared against `main` unless maintainers identify a separately supported release line.

Runtime and toolchain requirements are maintained in the files used by each component: [root `package.json`](package.json) and [web `package.json`](apps/web/package.json) define the Node.js and pnpm ranges; [`Makefile`](Makefile), [API `Dockerfile`](apps/api/Dockerfile), and [worker `Dockerfile`](apps/worker/Dockerfile) define the Python runtime used locally and in containers. [`pyproject.toml`](pyproject.toml) sets Ruff's Python target version, not the product's supported release versions. These files describe runtime compatibility, not supported Stakes product releases.

## Scope

This policy covers security issues in the Stakes repository and its application code, including the web app, API, worker, shared packages, database migrations, deployment configuration, and GitHub Actions workflows. Issues in an external provider are in scope when the security defect is in Stakes' integration or handling of that provider; otherwise, report the issue to the provider.

## Reporting a vulnerability

Do not include vulnerability details in a public issue, pull request, or discussion. Report suspected vulnerabilities through the maintainers' approved private security channel:

**Private reporting contact:** [hey@vinod.one](mailto:hey@vinod.one) (listed on the [Stakes status page](https://status.vinod.one/)). Use the subject `Security vulnerability report — Stakes`.

No fixed acknowledgement or resolution timeline is currently promised.

When possible, include the affected component, relevant commit or deployment, impact, and safe reproduction steps. Do not include real credentials, customer data, or secrets in a report.

## Safe testing

- Test only accounts and data you control, preferably in a non-production environment.
- Do not access, modify, retain, or disclose another user's data.
- Do not place real trades or attempt live-money execution as part of testing.
- Avoid destructive actions and high-volume testing. Stop if you encounter data or credentials that are not yours, and report the exposure privately.

## Security invariants for code changes

- Keep account access bound to an authenticated, authorized account context; fail closed on cross-account access or missing context.
- Keep broker credentials, service-role keys, and provider tokens server-side. Do not log or return raw secret material.
- Keep tests and local fixtures paper-only; a security report or code review does not authorize live trading or production mutations.
- Preserve production deployment and recovery safeguards when changing infrastructure or release workflows.

The detailed project rules are in [`docs/tenant-context.md`](docs/tenant-context.md), [`docs/secrets.md`](docs/secrets.md), [`docs/production-broker-integrations.md`](docs/production-broker-integrations.md), and [`docs/deployment-safety.md`](docs/deployment-safety.md).
