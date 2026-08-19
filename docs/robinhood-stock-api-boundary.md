# Robinhood stock API boundary

Updated: 2026-08-18

## Decision

Robinhood is not eligible for the first Stakes stock lane as a primary,
fallback, or production-ready broker provider.

Robinhood documents two relevant official surfaces:

- The [Robinhood Crypto Trading API](https://docs.robinhood.com/crypto/trading/)
  provides authenticated account, holdings, quotes, and order endpoints for
  crypto. Its documented paths and symbols are crypto-only.
- The [Robinhood Trading MCP](https://robinhood.com/us/en/support/articles/agentic-trading-overview/)
  is an official agent product. It can read account information, balances,
  positions, and order history, and it can place investment orders through a
  dedicated Agentic account.

The MCP is not a general Robinhood brokerage API that Stakes can own as a
server-side provider adapter. It does not document the account-scoped API
contracts, paper environment, order lifecycle, fills, cancellation, and
reconciliation behavior required by the first stock workflow. Stakes must not
use private or reverse-engineered Robinhood endpoints to fill those gaps.

The provider decision is therefore:

- Keep Schwab as the starting stock provider and Alpaca as the documented
  fallback for the first lane.
- Keep Robinhood outside the first stock trading desk.
- Keep the existing Robinhood integration boundary crypto-only. See
  [Production Broker Integrations](production-broker-integrations.md).
- Re-evaluate Robinhood only after a supported stock API or an explicitly
  approved MCP integration meets the complete Stakes safety and reconciliation
  contract.

## Capability matrix

The matrix records the evidence available from official Robinhood material and
the resulting Stakes boundary. `Partial` means that an official surface exists
but does not meet the required broker-adapter contract.

| Required operation | Result | Official evidence | Stakes interpretation |
| --- | --- | --- | --- |
| Authentication | Partial | The Crypto API documents API-key, signature, and timestamp authentication. The MCP uses an AI-platform connection and an Agentic account. | No supported Stakes-owned stock credential or OAuth flow is documented. Do not collect stock credentials or tokens. |
| Account discovery | Partial | The MCP can read all Robinhood accounts and account numbers, but it can place trades only in the Agentic account. The Crypto API discovers crypto accounts. | Read access through an agent product is not an account-scoped stock adapter. The dedicated Agentic-account restriction is incompatible with the first lane. |
| Balances | Partial | The MCP documentation lists balances as readable. The Crypto API documents crypto account data. | No documented stock API response contract, freshness metadata, or server-side sync path is available for Stakes. |
| Positions | Partial | The MCP documentation lists positions as readable. The Crypto API documents crypto holdings. | No documented stock position endpoint or normalized account snapshot contract is available for a Stakes adapter. |
| Quotes and market data | Unsupported for the Stakes adapter | The Crypto API documents crypto quotes. The MCP overview gives examples of agent market-data analysis but does not publish a stock quote API contract. | Do not treat app or agent responses as a stable stock market-data integration. |
| Order submission | Partial — Agentic only | The MCP can place investment orders, but only in the Robinhood Agentic account. The documented API order endpoints are crypto endpoints. | No general stock order endpoint or paper stock route is documented. Do not submit stock orders from Stakes. |
| Order status and fills | Insufficient evidence | The MCP provides read access to order history. The Crypto API documents crypto order executions. | No public stock order-status, fill, or execution-event contract is available for status tracking and reconciliation. |
| Restrictions and capabilities | Explicit boundary | Robinhood says trading APIs require written authorization and points users to the Crypto Trading API. The MCP is limited to the Agentic account. | Written authorization, account scope, action scope, environment, and operational limits are not defined for a Stakes stock adapter. Treat the route as unsupported. |
| Paper versus live separation | Unsupported | The reviewed official stock material does not document a paper stock environment. The Agentic account is a brokerage account. | No live-capable integration can proceed without a safe paper, mock, or dry-run boundary and explicit live gates. |

## Limitations and integration risks

- The MCP is a platform-mediated agent surface, not a stable HTTP contract that
  Stakes can authenticate, version, retry, and reconcile as a broker adapter.
- Trading is restricted to a dedicated Agentic account. That does not support
  the first lane's connected-account selection and account-scoped portfolio
  model.
- Public Robinhood material does not define stock fills, cancel or replace,
  execution events, reconciliation, or rate-limit behavior for a Stakes-owned
  integration.
- The documented Crypto Trading API must not be generalized to stocks. Crypto
  account numbers, holdings, symbols, order types, and eligibility rules are a
  different provider boundary.
- Robinhood's support guidance requires written authorization for trading APIs.
  An unofficial client, scraped endpoint, or mobile-app protocol is not
  production evidence.
- Robinhood's Agentic Trading documentation states that an agent can act
  without per-trade confirmation if configured to do so. That is not a
  substitute for Stakes confirmation, actor, reason, risk checks, and audit
  records.

## Evidence reviewed

Reviewed on 2026-08-18:

- [Robinhood Crypto Trading API documentation](https://docs.robinhood.com/crypto/trading/)
  — documents crypto accounts, holdings, quotes, orders, and authentication.
- [Robinhood Crypto Trading API support article](https://robinhood.com/us/en/support/articles/crypto-api/)
  — describes the supported API as crypto trading and lists its read actions.
- [Robinhood third-party connections guidance](https://robinhood.com/us/en/support/articles/third-party-connections/)
  — says trading APIs require written authorization and directs users to the
  Crypto Trading API.
- [Robinhood Agentic Trading overview](https://robinhood.com/us/en/support/articles/agentic-trading-overview/)
  — documents the official MCP surface, its account access, Agentic-account
  restriction, and investment-order behavior.
- [Robinhood Crypto gateway](../apps/api/app/robinhood_crypto.py) — shows that
  the current Stakes implementation signs and calls Robinhood Crypto routes,
  not stock routes.

## Re-entry requirements

Reconsider this boundary only when all of the following are available and
approved:

1. An official, supported stock integration contract and authorization model.
2. Account discovery and account-scoped balances and positions with source and
   refresh timestamps.
3. Stock quotes, order submission, status, fills, cancel or replace, and
   reconciliation semantics.
4. Paper, mock, or dry-run execution that is separate from live credentials.
5. Explicit action scopes, confirmation, risk gates, audit events, rate-limit
   handling, and an operator-owned incident path.

Until then, no Robinhood stock credentials, sync adapter, order route, or live
execution path should be added to Stakes.
