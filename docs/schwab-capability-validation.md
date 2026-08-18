# Schwab capability validation

Updated: 2026-08-18

## Decision

No-go for a live pilot.

Schwab is the starting broker for the first stock lane, but this integration is
live-only and has no paper environment. Stakes can validate OAuth, account
discovery, read-only balances and positions, and market-data history. Live order
execution remains disabled until the product has preview mapping, reconciliation,
audit persistence, rotated-token persistence, and safety gates.

Alpaca remains the fallback provider. Robinhood is not a fallback for this lane.

## Repeatable smoke test

The default validation uses deterministic mocked HTTP responses. It does not
contact Schwab, use credentials, or place orders.

```sh
cd apps/api
STAKES_AUTH_MODE=local STAKES_LOCAL_AUTH_TOKEN=local-test-token \
  ../../.venv/bin/python -m unittest discover -s tests -p 'test_schwab*.py'
```

The suite covers:

- OAuth state signing, authorization-code exchange, refresh, account discovery,
  and selected-account connection.
- Account balances, equity positions, unsupported-position warnings, and safe
  provider error mapping.
- Market-data price-history normalization and provider error mapping.
- Order submission payloads, order status and fills, cancel, replace, and order
  provider error mapping.
- Secret redaction from normalized metadata and the capability report.

The deterministic capability result is exposed by
`apps/api/app/schwab_validation.py` and tested by
`apps/api/tests/test_schwab_validation.py`.

For an operator-run target check, provide an access token and the account hash
that must be present in Schwab account discovery. Target mode only reads account
discovery, balances, positions, and price history. It never submits, replaces,
cancels, or changes an order.

```sh
cd apps/api
SCHWAB_SMOKE_ACCESS_TOKEN='set-in-your-shell' \
SCHWAB_SMOKE_ACCOUNT_HASH='set-in-your-shell' \
  ../../.venv/bin/python -m scripts.schwab_capability_smoke --target
```

The target command was not run for this change because it requires operator
credentials. Do not place credentials in the repository, logs, or Plane.

## Capability matrix

| Operation | Result | Evidence | Pilot limitation |
| --- | --- | --- | --- |
| OAuth connection and account discovery | Supported | `SchwabOAuth*`, accountNumbers adapter, and route tests | Requires a real Schwab production app and account. |
| Balances and positions | Supported | `SchwabPortfolioGateway` and portfolio tests | Non-equity positions are reported as warnings. |
| Quotes and market data | Partial | Price-history adapter and tests | Real-time quotes are not a registered product capability. |
| Real-time quotes | Unsupported | Capability registry and read-only target scope | The first stock slice cannot claim current quote support. |
| Paper trading | Unsupported | Broker limitations and target scope | Schwab access is live-only, so validation must remain read-only. |
| Order submission | Unsupported | Mocked adapter payload test only | Not exposed to UI or strategy execution. |
| Order status and fills | Unsupported | Mocked normalization test only | No live persistence or reconciliation workflow. |
| Cancel and replace | Unsupported | Mocked gateway tests only | Not exposed as live product actions. |
| Provider error mapping | Supported | Safe non-success error mapping tests | Response bodies and provider secrets are not retained. |
| Rate-limit handling | Unsupported | Mocked 429 mapping test | No retry, backoff, `Retry-After` handling, telemetry, or circuit breaker. |

## Required operational controls before a live go decision

- Keep OAuth secrets and tokens in server-side storage only.
- Keep live execution disabled by default.
- Add explicit order preview, user confirmation, risk gates, audit events, and
  account-hash scoping.
- Persist rotated refresh tokens safely.
- Reconcile submitted orders, statuses, fills, cancellations, and positions.
- Add provider rate-limit handling and operator-visible failure state.
