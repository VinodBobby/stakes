# Polymarket Integration Requirements

Last updated: 2026-06-22

## Purpose

Add Polymarket-based prediction market support to Stakes without weakening the
existing account-scoped architecture, backend-only secret handling, audit model,
worker queue boundaries, or trading safety controls.

This requirement treats Polymarket as a separate prediction-market venue inside
the same Stakes platform account experience. It should not be modeled as a normal
equity broker because Polymarket uses event markets, outcome tokens, CLOB
orders, wallet signatures, pUSD collateral, on-chain settlement, and market
resolution flows instead of stock/cash portfolio holdings and broker account
orders.

## Product Stance

- Keep Polymarket visible inside the existing Stakes solution as a new
  "Prediction Markets" area.
- Reuse the existing platform account, profile, RBAC, Supabase Auth, Supabase
  Vault, Doppler, API, worker, audit, and kill-switch patterns.
- Do not expose wallet private keys, CLOB API credentials, builder credentials,
  service-role keys, or provider secrets to browser code.
- Start with read-only market intelligence and simulated trading.
- Enable real order placement only after compliance review, geoblock checks,
  explicit feature flags, wallet custody decisions, audit events, reconciliation,
  and kill-switch enforcement are complete.
- Do not route Polymarket orders through the existing stock `paper_orders` flow
  without a prediction-market-specific order intent and position model.

## Non-Goals

- No browser-side Polymarket trading client.
- No automatic live betting or autonomous order submission.
- No VPN, proxy, or geoblock circumvention support.
- No use of a user wallet private key in frontend code.
- No attempt to normalize prediction-market positions into the current
  stock/cash-only portfolio snapshot contract.
- No broad market-data warehouse for all Polymarket events in the MVP.
- No market-maker automation until basic read, preview, order, reconcile, and
  safety flows are proven.

## Architecture Decision

Use a separate prediction-market domain model, but plug it into existing Stakes
runtime boundaries.

```text
apps/web
  Prediction Markets UI
  Calls Stakes API only

apps/api
  Account-scoped REST routes
  Polymarket market-data adapter
  Polymarket credential resolver
  Order preview and guardrails
  Audit event writes

apps/worker
  Market sync jobs
  Orderbook sync jobs
  Position sync jobs
  Order reconciliation jobs
  Resolution/redeem jobs

Postgres
  Prediction market events, markets, outcomes
  Prediction orders, fills, positions, resolution state

Supabase Vault
  Wallet/session signer material if supported
  CLOB L2 credentials
  Builder/relayer credentials

Doppler
  Environment-level Polymarket API URLs
  Optional service-level credentials
```

## Shared Requirements

- Every route must be scoped by `platform_account_id`.
- Every write must verify platform account membership and RBAC.
- Every provider request must record normalized request metadata and must not
  persist raw provider payloads by default.
- Every trading-capable workflow must check:
  - platform account kill switch,
  - provider credential readiness,
  - provider geoblock result,
  - feature flag state,
  - max order notional,
  - max market exposure,
  - market status,
  - market resolution date,
  - liquidity and slippage limits,
  - explicit user approval.
- All secrets must stay server-side in Supabase Vault or Doppler.
- Read-only market data may be enabled before credential storage.
- Trading must be disabled by default in all environments.

## Feature Breakdown

### Feature 1: Provider Capability Registration

Requirement:
Add Polymarket as a provider capability without enabling execution by default.

Expected behavior:
- API advertises a new provider surface such as `prediction_market_integrations`
  or an expanded integration registry that can distinguish broker integrations
  from prediction-market venues.
- UI renders available capabilities from the API response, not hardcoded provider
  names.
- Polymarket initially advertises market data, market discovery, orderbook
  read, simulated trading, and optional credential storage.
- Polymarket does not advertise live order submit until all execution gates are
  complete.

Implementation notes:
- Prefer a separate prediction-market registry over adding `polymarket` to the
  current broker enum if doing so would force prediction markets into the broker
  account model.
- If the existing broker integration registry is reused, add an explicit venue
  category such as `broker`, `crypto_broker`, and `prediction_market`.

Acceptance criteria:
- `GET /prediction-market-integrations` or equivalent returns Polymarket
  metadata.
- The response includes capabilities, setup fields, limitations, docs URL, and
  execution status.
- UI can show Polymarket as read-only without exposing trading controls.

### Feature 2: Market Discovery

Requirement:
Users can browse and search Polymarket events and markets from the Stakes UI.

Expected behavior:
- User can search by keyword, tag, category, status, volume, liquidity, and
  close date.
- User can open an event and see all related markets.
- User can open a market and see outcomes, token IDs, prices, volume, liquidity,
  market status, close date, resolution source, and warnings.
- Data refreshes through the API, not directly from the browser to Polymarket.

Implementation notes:
- Use Polymarket public market data endpoints for read-only discovery.
- Cache selected markets/events only when viewed or watchlisted.
- Store provider IDs, slugs, event IDs, market IDs, condition IDs, outcome token
  IDs, and timestamps needed for reproducible order previews.

Acceptance criteria:
- A platform account can search markets and save a watchlist item.
- Market detail shows Yes/No outcomes and current indicative prices.
- No credential is required for market browsing.
- Provider request metadata is recorded for backend calls that are persisted.

### Feature 3: Watchlists and Research Notes

Requirement:
Users can track markets without placing orders.

Expected behavior:
- User can add/remove a market from a platform-account watchlist.
- User can assign tags and internal notes.
- User can mark a thesis, probability estimate, and confidence.
- User can see stale-data warnings when cached data is old.

Implementation notes:
- Keep watchlists account-scoped.
- Avoid AI-generated order actions in this feature. AI may summarize market
  context only as a decision-support artifact.

Acceptance criteria:
- Watchlist records are isolated by platform account.
- Notes and thesis history are auditable.
- Removing a watchlist item does not delete market reference data needed by
  orders or audit events.

### Feature 4: Orderbook and Price Data

Requirement:
Users can inspect current orderbook, midpoint, spread, last trade price, and
  recent price history.

Expected behavior:
- Market detail shows best bid, best ask, midpoint, spread, depth, recent trades
  or price history, and last refresh time.
- UI distinguishes cached data from live-refreshed data.
- User can refresh orderbook data manually.
- Worker can run selective sync for watchlisted or active-position markets.

Implementation notes:
- Do not bulk ingest all Polymarket orderbooks.
- Use selective caching for markets a platform account watches or trades.
- WebSocket streaming can be a later enhancement after REST polling works.

Acceptance criteria:
- API returns normalized orderbook snapshots.
- UI displays stale/incomplete/missing data states.
- Worker job can refresh selected markets idempotently.

### Feature 5: Simulated Trading

Requirement:
Users can simulate Polymarket orders before real execution exists.

Expected behavior:
- User chooses market, outcome, side, size, limit price, and order type.
- API calculates estimated cost, max loss, payout, implied probability,
  slippage, liquidity, and scenario outcomes.
- Simulated fills can be generated from current orderbook data.
- Results are clearly labeled as simulated and cannot be mistaken for real
  Polymarket positions.

Implementation notes:
- This can ship before credential storage.
- Use a prediction-market-specific simulated order table, not `paper_orders`.
- Keep simulation deterministic enough to support later strategy/backtest work.

Acceptance criteria:
- A user can create a simulated order preview and save it.
- Simulated order records do not require Polymarket credentials.
- Audit events identify the action as simulation only.

### Feature 6: Credential and Wallet Setup

Requirement:
Support Polymarket credentials only through backend-owned storage and explicit
readiness states.

Expected behavior:
- User can configure a Polymarket route only through API-owned credential flows.
- Browser never receives private keys, CLOB API secret, passphrase, builder
  secret, or service-role material.
- Stored metadata includes wallet address, funder/deposit wallet address,
  credential status, environment, last validated timestamp, and last four
  display data where safe.
- Credential validation is available without re-entering secrets.

Implementation notes:
- Prefer the current Supabase Vault pattern used by broker credentials.
- New API users should be evaluated against Polymarket deposit wallet guidance.
- If private keys are supported, require a separate custody/security decision
  before implementation. Consider remote signer or KMS support before storing
  raw keys.
- Store L2 CLOB API credentials separately from any L1 signer material.
- Store builder/relayer credentials separately from CLOB trading credentials.

Acceptance criteria:
- Credential material is stored only through service-role RPCs.
- Credential responses return metadata only.
- Validation records provider request metadata and outcome.
- Trading remains unavailable until all credential readiness states pass.

### Feature 7: Geoblock and Compliance Gate

Requirement:
All real order placement must be blocked unless geographic eligibility and
compliance state are explicitly clear.

Expected behavior:
- API checks Polymarket geoblock status before order preview submission and
  before order placement.
- If blocked, UI shows order placement unavailable and hides submit actions.
- The geoblock result is not treated as permanent; it must be refreshed near
  order time.
- Admin settings can disable Polymarket execution at the platform account level.

Implementation notes:
- Polymarket documentation lists `GET https://polymarket.com/api/geoblock` as
  the geoblock check and documents blocked countries and regions.
- As of this document date, Polymarket docs list `US` as blocked for order
  placement. Stakes must therefore keep real Polymarket order submission disabled
  for US users unless that official status and legal review change.

Acceptance criteria:
- API refuses real order preview and submit when geoblock returns blocked.
- Geoblock failures are auditable.
- Tests cover blocked, allowed, unknown, timeout, and malformed responses.

### Feature 8: Real Order Preview

Requirement:
Before any real Polymarket order can be submitted, Stakes must generate a
provider-specific order preview.

Expected behavior:
- Preview includes event, market, outcome, token ID, side, order type, limit
  price, size, estimated cost, max loss, max payout, implied probability,
  liquidity available, slippage estimate, fee estimate where available, and
  expiration/time-in-force.
- Preview includes all guardrail results.
- Preview expires quickly and must be regenerated before submit.
- Preview does not place an order.

Implementation notes:
- Use the current Stakes pattern where preview and submit are separate actions.
- Store the exact market metadata and orderbook snapshot used by the preview, or
  a normalized digest sufficient for audit.
- Require user approval after preview creation.

Acceptance criteria:
- Preview creation cannot submit a live order.
- Submit endpoint rejects expired previews.
- Preview captures provider request metadata without storing raw payloads.

### Feature 9: Real Order Submission

Requirement:
Submit Polymarket orders only after preview approval and all safety checks pass.

Expected behavior:
- User approves a current preview.
- API checks kill switch, credential readiness, geoblock, market status, exposure
  limits, preview freshness, and idempotency key.
- API submits through a backend Polymarket adapter.
- API stores normalized provider order ID, status, order args, and request
  metadata.
- UI shows pending, open, partially filled, filled, canceled, rejected, failed,
  and settlement-pending states.

Implementation notes:
- Use official SDKs where practical instead of hand-rolling EIP-712 signing and
  HMAC request construction.
- Treat CLOB L1 signing, L2 credentials, and deposit wallet signature type as
  explicit adapter configuration.
- Use idempotency keys per platform account, market, preview, and submit attempt.

Acceptance criteria:
- Duplicate submit attempts do not create duplicate orders.
- Kill switch blocks submit.
- Credential/geoblock failures block submit.
- Every submit attempt writes an audit event.

### Feature 10: Order Management

Requirement:
Users can inspect, cancel, and reconcile Polymarket orders.

Expected behavior:
- User can list orders by platform account, market, status, and date range.
- User can view provider order details and local audit trail.
- User can cancel open orders when supported.
- Worker reconciles open orders against provider status.

Implementation notes:
- Add order cancel only after submit and reconciliation are stable.
- Order modify can be modeled as cancel-and-replace unless Polymarket adapter
  support and product semantics justify a separate operation.

Acceptance criteria:
- Cancel writes audit events.
- Worker reconciliation updates stale open orders.
- UI never assumes a provider order is filled without reconciliation.

### Feature 11: Position Sync

Requirement:
Users can view Polymarket positions without forcing them into the stock/cash
portfolio model.

Expected behavior:
- Positions show event, market, outcome, quantity, average entry price, current
  estimated value, cost basis, unrealized P/L, realized P/L if available, and
  resolution status.
- Position view separates open, closed, resolved, and redeemable positions.
- Positions can be refreshed on demand.

Implementation notes:
- Use a prediction-market-specific position schema.
- Keep provider profile/position endpoints server-side.
- Add warnings where provider values are incomplete or stale.

Acceptance criteria:
- Position sync is scoped by platform account and credential route.
- Sync can run as an API action and worker job.
- Position records preserve market/outcome identity even after market close.

### Feature 12: Resolution and Redemption

Requirement:
Users can track market resolution and, when supported, redeem winning positions.

Expected behavior:
- Market detail shows resolution status and source.
- Position detail shows whether the outcome is pending, won, lost, voided, or
  redeemable.
- Redemption is a separate explicit action, not automatic.
- Redemption requires the same safety, credential, and geoblock/compliance gates
  as other wallet actions where applicable.

Implementation notes:
- Treat CTF split/merge/redeem as wallet/on-chain actions, separate from CLOB
  order placement.
- Redemption support should come after read, order, and reconciliation flows.

Acceptance criteria:
- Resolution sync updates market and position state.
- Redeem action, if enabled, writes audit events and provider request metadata.
- UI does not show redeem actions until the adapter reports readiness.

### Feature 13: Risk and Exposure Controls

Requirement:
Polymarket needs prediction-market-specific risk controls.

Expected behavior:
- Admin can configure max order notional, max market exposure, max event
  exposure, max category exposure, allowed categories, blocked categories, and
  minimum liquidity.
- API evaluates risk before preview and before submit.
- UI shows failed guardrails before the user can approve an order.

Implementation notes:
- Prediction-market outcomes can be correlated across markets and events; add
  event/category-level limits, not only individual market limits.
- Keep defaults conservative.

Acceptance criteria:
- Risk checks are deterministic and testable.
- Failed checks block submit.
- Risk results are stored with the preview and submit audit trail.

### Feature 14: Strategy and Backtest Support

Requirement:
Polymarket strategies must be separate from equity allocation strategies.

Expected behavior:
- User can define prediction-market strategy ideas using watchlists, market
  filters, probability thresholds, liquidity thresholds, and event categories.
- Backtests use historical price/orderbook data when available.
- Strategy outputs are decision-support artifacts until explicitly approved.

Implementation notes:
- Do not let existing equity strategy deployments generate Polymarket orders.
- Store prediction-market strategy artifacts in a separate subtype or namespace.
- If AI is used, it cannot place orders or change deployability on its own.

Acceptance criteria:
- Strategy artifacts clearly identify `venue = polymarket`.
- Strategy output can generate simulated previews before real previews.
- Live execution remains disabled unless separately approved.

### Feature 15: UI Integration

Requirement:
Expose Polymarket in the app without making it look like a normal brokerage
account.

Expected behavior:
- Navigation adds a "Prediction Markets" area.
- Screens include market search, watchlist, market detail, simulated order,
  credentials, positions, orders, and settings.
- Existing connected financial account screens may link to Polymarket settings
  only if the provider registry distinguishes venue type.
- Real trading controls are hidden unless API capabilities say they are enabled.

Implementation notes:
- UI should call API capability endpoints to decide what actions are available.
- Labels must distinguish simulated actions from real orders.

Acceptance criteria:
- Read-only users cannot see submit actions.
- Admin-disabled execution hides submit actions.
- Blocked geoblock state hides or disables submit actions.

### Feature 16: Observability and Operations

Requirement:
Polymarket integration must be operable in production.

Expected behavior:
- Health/readiness checks report missing environment names without exposing
  values.
- Provider request failures are categorized.
- Worker jobs expose status, retries, and final failure reasons.
- Audit event filters include Polymarket actions.

Implementation notes:
- Add provider request metadata with `provider = POLYMARKET`.
- Add structured logs around adapter calls, but never log secrets or raw signed
  payloads.
- Add rate-limit handling and backoff for public data and authenticated calls.

Acceptance criteria:
- Readiness reports configured/missing Polymarket runtime settings.
- Worker retries are bounded and idempotent.
- Audit events can reconstruct what action was requested and by whom.

## Proposed Phases

### Phase 0: Decision and Compliance Gate

Deliverables:
- Confirm whether Stakes is allowed to enable Polymarket order placement for its
  expected users and jurisdictions.
- Decide wallet custody model: no private-key storage, KMS/remote signer,
  deposit wallet/session signer, or another approved model.
- Decide whether Polymarket belongs in the existing broker registry or a new
  prediction-market registry.

Exit criteria:
- Written decision on execution eligibility.
- Written decision on signer custody.
- Real order placement remains disabled until both decisions are complete.

### Phase 1: Read-Only Market Data MVP

Deliverables:
- Provider capability registration.
- Market/event search.
- Market detail.
- Watchlists.
- Orderbook snapshot.
- Selective cache tables.

Exit criteria:
- No credentials required.
- No order submission code path exists.
- UI can browse and watch markets.

### Phase 2: Simulation MVP

Deliverables:
- Simulated order preview.
- Simulated fills from orderbook snapshot.
- Simulated position view.
- Basic prediction-market strategy artifact subtype.

Exit criteria:
- Simulation actions are auditable.
- Simulation cannot call authenticated Polymarket order APIs.

### Phase 3: Credential Setup and Read-Only Account Sync

Deliverables:
- Vault-backed credential storage.
- Credential validation.
- Geoblock check.
- Read-only positions/account sync.
- Worker sync jobs.

Exit criteria:
- Browser receives only metadata.
- Trading capability remains disabled.
- Position sync works without order placement.

### Phase 4: Controlled Real Trading

Deliverables:
- Real order preview.
- Real order submit.
- Cancel.
- Reconciliation.
- Risk/exposure controls.
- Kill-switch enforcement.
- Compliance/geoblock gating.

Exit criteria:
- Submit requires fresh preview and explicit approval.
- All safety gates are tested.
- Real trading is feature-flagged and off by default.

### Phase 5: Resolution, Redemption, and Advanced Workflows

Deliverables:
- Resolution sync.
- Redeem support.
- Strategy/backtest enhancements.
- WebSocket streaming if needed.
- Market-maker workflows only after separate approval.

Exit criteria:
- Redemption is explicit and audited.
- Advanced automation has separate risk controls.

## Data Model Additions

Recommended new tables:

- `prediction_market_venues`
- `prediction_market_events`
- `prediction_markets`
- `prediction_market_outcomes`
- `prediction_market_watchlist_items`
- `prediction_market_orderbook_snapshots`
- `prediction_market_order_previews`
- `prediction_market_orders`
- `prediction_market_fills`
- `prediction_market_positions`
- `prediction_market_resolution_events`
- `prediction_market_risk_policies`
- `prediction_market_provider_requests`

Key fields:

- `platform_account_id`
- `venue`
- `provider_event_id`
- `provider_market_id`
- `condition_id`
- `outcome_token_id`
- `outcome_label`
- `side`
- `price`
- `size`
- `notional`
- `max_loss`
- `max_payout`
- `provider_order_id`
- `provider_status`
- `credential_route_id`
- `request_metadata`
- `raw_payload_stored = false`

Migration rules:

- Every tenant-owned table must include `platform_account_id`.
- Provider IDs should be indexed.
- Order submit idempotency keys must be unique.
- Do not store raw provider payloads unless a later explicit retention policy is
  approved.

## API Surface

Candidate routes:

```text
GET  /prediction-market-integrations
GET  /accounts/{platform_account_id}/prediction-markets/search
GET  /accounts/{platform_account_id}/prediction-markets/events/{event_id}
GET  /accounts/{platform_account_id}/prediction-markets/markets/{market_id}
POST /accounts/{platform_account_id}/prediction-markets/watchlist
DEL  /accounts/{platform_account_id}/prediction-markets/watchlist/{item_id}

GET  /accounts/{platform_account_id}/prediction-markets/markets/{market_id}/orderbook
POST /accounts/{platform_account_id}/prediction-markets/markets/{market_id}/refresh

POST /accounts/{platform_account_id}/prediction-markets/simulated-order-preview
POST /accounts/{platform_account_id}/prediction-markets/real-order-preview
POST /accounts/{platform_account_id}/prediction-markets/orders
GET  /accounts/{platform_account_id}/prediction-markets/orders
GET  /accounts/{platform_account_id}/prediction-markets/orders/{order_id}
POST /accounts/{platform_account_id}/prediction-markets/orders/{order_id}/cancel
POST /accounts/{platform_account_id}/prediction-markets/orders/{order_id}/reconcile

POST /accounts/{platform_account_id}/prediction-markets/credentials
GET  /accounts/{platform_account_id}/prediction-markets/credentials
POST /accounts/{platform_account_id}/prediction-markets/credentials/{credential_id}/validate
POST /accounts/{platform_account_id}/prediction-markets/credentials/{credential_id}/sync-positions

GET  /accounts/{platform_account_id}/prediction-markets/positions
POST /accounts/{platform_account_id}/prediction-markets/resolutions/sync
POST /accounts/{platform_account_id}/prediction-markets/positions/{position_id}/redeem
```

## Worker Jobs

Recommended job types:

- `polymarket_market_sync`
- `polymarket_orderbook_sync`
- `polymarket_position_sync`
- `polymarket_order_reconcile`
- `polymarket_resolution_sync`
- `polymarket_redeem`

Worker requirements:

- Jobs must be account-scoped.
- Jobs must be idempotent.
- Jobs must not receive raw secrets in payloads.
- Jobs must resolve credentials server-side.
- Jobs must record bounded retry attempts and final error categories.

## Runtime Configuration

Candidate Doppler/server-only names:

```text
POLYMARKET_CLOB_API_URL
POLYMARKET_GAMMA_API_URL
POLYMARKET_DATA_API_URL
POLYMARKET_RELAYER_URL
POLYMARKET_CHAIN_ID
POLYMARKET_REQUEST_TIMEOUT_SECONDS
POLYMARKET_TRADING_ENABLED
POLYMARKET_SIMULATION_ENABLED
POLYMARKET_GEOBLOCK_CHECK_ENABLED
POLYMARKET_MAX_ORDER_NOTIONAL_DEFAULT
POLYMARKET_MAX_MARKET_EXPOSURE_DEFAULT
```

Rules:

- `POLYMARKET_TRADING_ENABLED` must default to false.
- Browser code must not receive any non-public Polymarket config.
- Readiness checks may report missing variable names, never values.

## Open Source Library Recommendation

Primary recommendation for a Python-heavy Stakes backend:

| Library | Use | Recommendation |
| --- | --- | --- |
| `py-clob-client-v2` | Python CLOB market data, auth, order placement, cancel, account data | Best current fit for API/worker execution because Stakes backend is Python-first. |
| `py-sdk` | Unified Python SDK beta | Track closely; prefer once stable because Polymarket recommends it for new projects. |
| `@polymarket/clob-client-v2` | TypeScript CLOB client | Useful reference and potential Node tooling, but do not use from browser code. |
| `ts-sdk` | Unified TypeScript SDK beta | Track for future full TypeScript tooling, currently beta. |
| `polymarket_client_sdk_v2` | Rust client | Strong option for future low-latency or standalone services; not necessary for MVP. |
| `@polymarket/builder-relayer-client` / `py-builder-relayer-client` | Deposit wallet and gasless transaction flows | Use only if the selected wallet model needs deposit wallet or relayer flows. |
| `polymarket-cli` | CLI for market browsing, JSON output, orders, wallet actions | Good operator/reference tool, but experimental and not a production library dependency. |
| Legacy `py-clob-client` | Old Python CLOB client | Avoid for new work; use v2 or unified SDK direction. |

Current source signals:

- Polymarket docs list official open-source TypeScript, Python, and Rust clients
  that support CLOB market data, order management, and authentication.
- Polymarket docs state the new unified TypeScript and Python SDKs are available
  in beta.
- The v2 CLOB clients have working examples and active GitHub repositories.
- The CLI has far more GitHub stars than the SDK repos, but it warns it is early,
  experimental software and should not be treated as the core production
  dependency.

## Source Links

- Polymarket documentation: https://docs.polymarket.com/
- Polymarket CLOB trading overview: https://docs.polymarket.com/trading/overview
- Polymarket Clients and SDKs: https://docs.polymarket.com/api-reference/clients-sdks
- Polymarket geographic restrictions: https://docs.polymarket.com/api-reference/geoblock
- Polymarket deposit wallets: https://docs.polymarket.com/trading/deposit-wallets
- `py-clob-client-v2`: https://github.com/Polymarket/py-clob-client-v2
- `@polymarket/clob-client-v2`: https://github.com/Polymarket/clob-client-v2
- `polymarket_client_sdk_v2`: https://github.com/Polymarket/rs-clob-client-v2
- `py-sdk`: https://github.com/Polymarket/py-sdk
- `ts-sdk`: https://github.com/Polymarket/ts-sdk
- `polymarket-cli`: https://github.com/Polymarket/polymarket-cli

## Open Questions

- Are Stakes users legally allowed to place Polymarket orders from their expected
  jurisdictions?
- Should Stakes support only read-only Polymarket intelligence for US users?
- What signer custody model is acceptable?
- Should Polymarket be implemented as a new prediction-market registry or as a
  categorized provider inside the existing broker integration registry?
- Should real Polymarket trading be limited to admin users or a separate role?
- What categories should be blocked by default, such as sports, politics, or
  thin-liquidity markets?
- What are the default order, market, event, and daily exposure limits?
- How long should orderbook snapshots and provider request metadata be retained?

## Implementation Readiness Checklist

- [ ] Compliance decision documented.
- [ ] Wallet custody decision documented.
- [ ] Provider registry design chosen.
- [ ] Read-only market data adapter implemented.
- [ ] Watchlist and market cache migrations added.
- [ ] Simulation preview implemented.
- [ ] Vault-backed credential storage implemented.
- [ ] Geoblock gate implemented and tested.
- [ ] Risk policy model implemented.
- [ ] Real order preview implemented.
- [ ] Real order submit implemented behind feature flag.
- [ ] Reconciliation worker implemented.
- [ ] Position sync implemented.
- [ ] Audit events implemented for every sensitive action.
- [ ] Kill switch enforced before every real trading action.
- [ ] UI hides real trading controls unless API capabilities allow them.
- [ ] Lint and relevant API/worker/web tests pass.
