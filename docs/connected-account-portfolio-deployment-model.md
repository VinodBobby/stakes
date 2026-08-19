# Connected Account, Portfolio, and Deployment Model

This document defines the canonical domain model for the stock trading desk. It
separates the internal platform account from each external brokerage account and
keeps strategy deployments account-specific.

## Identity and ownership

### Platform account

The `platform_account_id` is the tenant boundary. Every strategy, deployment,
connected financial account, portfolio snapshot, job, and audit event belongs to
one platform account. API routes must resolve this context from the authenticated
request and must not accept an arbitrary account context without authorization.

### Connected financial account

A connected financial account represents one external account under a platform
account. Its stable identity is:

```text
(platform_account_id, connected_financial_account_id)
```

The record retains `provider`, `provider_environment`, `provider_account_id`,
`nickname`, `kind`, and `capabilities`. `provider_account_id` is the broker's
identifier when the provider exposes one. The internal connected-account ID is
the identifier used by Stakes when a provider does not expose a stable account
number.

The account also owns operational state:

- `status`: `active`, `invalid`, or `disabled`.
- `sync_status`: `synced`, `partial`, `failed`, or `needs_sync`.
- `freshness_status`: `fresh`, `stale`, `incomplete`, or `missing`.
- `reconciliation_status`: `reconciled` or `unreconciled`.
- `last_attempted_refresh_at` and `last_successful_refresh_at`.
- `sync_error`, containing a safe provider error summary without credentials.

The existing `connected_financial_accounts` table is the persistence boundary
for this entity. Broker credentials remain separate and server-side.

## Portfolio aggregation

A `portfolio_snapshot` is an account-scoped observation, not a replacement for
the connected account identity. The current persistence model stores the latest
snapshot per connected account. Its record key is:

```text
(platform_account_id, connected_financial_account_id)
```

`as_of` records when that observation was true. It is not part of the current
record key. A future historical-snapshot implementation may make `as_of` part
of a versioned history key, but it must preserve the same account identity.

Each snapshot carries `provider`, `provider_environment`, `provider_account_id`,
currency, equity, cash, buying power, stock market value, and cash allocation.
It contains the holdings, orders, and fills observed during that sync. Every
child record keeps the source account identity so aggregation cannot merge two
broker accounts that happen to hold the same symbol.

Snapshot freshness and reconciliation are explicit. A stale or partial snapshot
may be displayed for continuity, but it must be marked as such and must not be
treated as current data for a deployment risk decision. The sync request keeps
provider request metadata and safe warnings; raw provider payloads and secrets
do not cross the API boundary.

## Strategies and deployments

The existing `strategy_specs` and `strategy_versions` describe what a strategy
does. A deployment describes where one approved strategy version runs:

```text
strategy_deployment
  id
  platform_account_id
  strategy_version_id
  connected_financial_account_id
  allocation_policy
  status
  risk_limits
  permissions
  last_evaluated_at
  last_execution_at
```

One strategy version may have many deployments, but each deployment targets one
connected financial account. This prevents a strategy's allocation or risk
limits from leaking from one broker account into another.

### Deployment fields

- `strategy_version_id`: the immutable strategy version being deployed.
- `connected_financial_account_id`: the canonical internal ID of the account
  receiving the deployment. Provider account IDs remain metadata and are never
  used as the tenant key.
- `allocation_policy`: an object with `mode` (`percent_of_equity` or `notional`),
  `value`, and `currency` (required for notional mode). Percentage values must
  be greater than 0 and at most 100. Notional values must be greater than 0.
- `status`: `ready`, `running`, or `paused`, matching the current API contract.
- `risk_limits`: account-specific limits such as maximum position allocation,
  maximum order notional, daily loss limit, and cash buffer.
- `permissions`: the allowed actions for this deployment. A deployment cannot
  grant permissions that the platform account or connected account does not
  support.

`risk_limits` is a bounded object with `max_position_allocation_pct`,
`max_order_notional`, `max_daily_notional`, `max_daily_orders`,
`daily_loss_limit`, and `cash_buffer_pct`. Percentage values are in the
inclusive range 0–100; notional values are non-negative and use the deployment
currency; order counts are positive integers. The effective limit is the most
restrictive value of the platform-account, strategy, and deployment limits. A
missing stricter limit does not widen a broader limit. A proposed order that
exceeds an effective limit is rejected, recorded with the failed limit check,
and leaves the deployment unchanged. Repeated sync or reconciliation failures
pause the deployment rather than bypassing the limit.

The deployment must remain paused when the account is disabled, the kill switch
is armed, credentials are invalid, required capabilities are missing, or the
portfolio snapshot is stale beyond the configured freshness policy. Paper mode
is the only supported deployment environment in this story. A live environment,
live order permission, or live execution route must be rejected as out of scope;
this model does not enable live-money trading.

### Compatibility with the current API

The current API uses `/accounts/{platform_account_id}` as its account-scoped
route prefix. These are the current canonical routes:

```text
GET  /accounts/{platform_account_id}/connected-accounts
GET  /accounts/{platform_account_id}/portfolio/snapshots
GET  /accounts/{platform_account_id}/deployments
POST /accounts/{platform_account_id}/deployments
```

Existing deployment payloads expose `connected_account_name`, string
`allocation`, and a `caps` object. They remain read-compatible during migration.
The canonical write and persistence fields are
`connected_financial_account_id`, `allocation_policy`, and `risk_limits`; the
API should resolve the display name from the ID and reject a name-only
deployment once the migration is implemented.

The `caps` migration is deterministic:

```text
caps.max_notional_per_order -> risk_limits.max_order_notional
caps.max_daily_notional     -> risk_limits.max_daily_notional
caps.max_daily_orders       -> risk_limits.max_daily_orders
```

The migration preserves values and rejects conflicting values rather than
choosing one silently. New writes use `risk_limits`; reads may include `caps`
until all clients use the canonical shape.

There is no separate `/deployments/paper`, pause/resume, or rebalance route in
the current contract. `environment`, `status`, `caps`, and `allocation_policy`
belong to the deployment resource. Future pause, resume, and rebalance actions
must update that resource or add explicit action routes without creating a
second deployment identity. `/portfolio/current` remains the read endpoint for
the latest snapshot, optionally filtered by `connected_financial_account_id`;
`/portfolio/snapshots` is the account-level list endpoint.

## Capability and freshness rules

Capabilities are provider facts, not inferred permissions. Examples include
`account_read`, `positions_read`, `orders_read`, `orders_write`, and
`portfolio_sync`. The model records missing capabilities so the UI can explain
why an account or deployment is unavailable.

Before an execution decision, the API must verify all of the following:

1. The caller can access the platform account.
2. The deployment and connected account are active.
3. The connected account supports the requested action.
4. The latest usable portfolio snapshot meets the freshness policy.
5. The deployment allocation and risk limits pass validation.
6. The platform-account kill switch is inactive.

Failure returns a safe, actionable status. It does not fall back to another
account or silently use an older account's limits.

## API and UI shape

The API should expose account-scoped resources with explicit names, using the
existing route prefix:

```text
GET  /accounts/{platform_account_id}/connected-accounts
GET  /accounts/{platform_account_id}/portfolio/snapshots
GET  /accounts/{platform_account_id}/deployments
POST /accounts/{platform_account_id}/deployments
```

An update route is a planned extension, not a current route. If added, it must
use `PATCH /accounts/{platform_account_id}/deployments/{deployment_id}` and the
same canonical contract.

Deployment responses should include the strategy version, connected account
identity, allocation, status, risk limits, capability gaps, freshness status,
and safe sync warnings. They should not include broker credentials or raw
provider payloads.

### Canonical deployment contract

The implementation contract is:

```json
{
  "strategy_version_id": "string",
  "connected_financial_account_id": "string",
  "allocation_policy": {
    "mode": "percent_of_equity",
    "value": 25.0,
    "currency": null
  },
  "environment": "paper",
  "mode": "supervised",
  "schedule": "manual",
  "status": "ready",
  "risk_limits": {
    "max_position_allocation_pct": 25.0,
    "max_order_notional": 50000.0,
    "max_daily_notional": 50000.0,
    "max_daily_orders": 1,
    "daily_loss_limit": 1000.0,
    "cash_buffer_pct": 10.0
  },
  "permissions": {
    "read_account": true,
    "read_positions": true,
    "read_orders": true,
    "submit_paper_orders": true,
    "submit_live_orders": false
  }
}
```

`allocation_policy.mode` is `percent_of_equity` or `notional`. Its `value` is a
finite positive number; percentage values are at most 100, and notional values
require a three-letter `currency`. `environment` is the literal `paper` in this
story; `live` is rejected. `mode` is `supervised` or `automatic`. Deployment
status is `ready`, `running`, or `paused`.

The response adds `connected_financial_account_id`, the resolved provider and
environment, `freshness_status`, `reconciliation_status`, a list of
`capability_gaps` with `{code, message, required_action}`, and `gate_summary`.
Nullable operational fields are `approved_by_user_id`, `last_run`, `next_run`,
and `sync_error`. Safe error responses use the existing HTTP status classes and
stable codes: `401 AUTH_REQUIRED`, `403 ACCOUNT_ACCESS_DENIED` or
`CAPABILITY_NOT_SUPPORTED`, `404 CONNECTED_ACCOUNT_NOT_FOUND`, and `422
DEPLOYMENT_VALIDATION_FAILED` or `RISK_LIMIT_EXCEEDED`. Errors never include
credentials or raw provider payloads.

`permissions` is an allow-list requested by the deployment. In this story,
`submit_live_orders` must be false and any request that sets it true is rejected.
Each remaining requested permission must be supported by the connected account
capability set: `submit_paper_orders` requires paper-order capability, while
read permissions do not grant write permissions. The effective permissions are
the intersection of deployment permissions, provider capabilities,
platform-account policy, and kill-switch state. A failed intersection pauses or
rejects the deployment with a capability gap; it never silently downgrades to
another account.

The UI should present these concepts in separate surfaces:

- Connected Accounts: provider, nickname, account identity, capabilities, and
  sync health.
- Portfolio: balances and positions grouped by connected account, with freshness
  and reconciliation warnings.
- Deployments: strategy version, target account, allocation, status, risk limits,
  and the reason a deployment is paused or unavailable.

## Invariants

1. Every tenant-owned record has one `platform_account_id`.
2. A deployment targets exactly one connected financial account.
3. A strategy version can be deployed to multiple accounts through separate
   deployment records.
4. Account identity is preserved through connected-account, snapshot, holding,
   order, and fill records.
5. Allocations and risk limits are deployment-specific, never global strategy
   defaults at execution time.
6. Missing capabilities and stale data are visible states, not hidden nulls.
7. Credentials and raw provider payloads stay outside API and browser responses.
8. No state transition can bypass authorization, capability checks, freshness
   checks, risk limits, or the kill switch.
