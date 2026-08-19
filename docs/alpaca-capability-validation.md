# Alpaca Capability Validation

## Decision

Alpaca is a safe paper and reference fallback for the first stock trading desk.
It is not ready for a live pilot. The current Stakes gateway keeps live order
submission disabled and does not expose cancel or replace.

This validation uses the existing backend-only Alpaca boundary. Credentials and
raw provider payloads stay server-side. Smoke output contains normalized status
and request metadata only.

## Repeatable smoke test

Print the deterministic capability report without contacting Alpaca:

```sh
cd apps/api
../../.venv/bin/python -m scripts.alpaca_capability_smoke
```

Run paper account, position, asset, and historical-bar checks against a
configured paper account:

```sh
cd apps/api
../../.venv/bin/python -m scripts.alpaca_capability_smoke --target
```

The target command requires `ALPACA_PAPER_API_KEY` and
`ALPACA_PAPER_API_SECRET`. It never accepts live credentials. Add
`--paper-order` only when an operator intentionally wants one idempotent `$1`
paper market-order check. Reusing the same `--client-order-id` checks that a
repeat run does not create a second order. The check does not submit a live
order.

## Capability matrix

| Operation | Status | Current evidence and boundary |
| --- | --- | --- |
| Account connection and balances | Supported in paper | `GET /v2/account` is normalized by `AlpacaPaperTradingGateway.fetch_account`. |
| Positions | Supported in paper | `GET /v2/positions` is normalized by `fetch_positions`. |
| Quotes and market data | Partial | Stakes validates symbols and fetches historical bars. It does not yet expose a latest-quote or quote-freshness contract. |
| Order submission | Partial | The gateway submits paper market orders only. The product has no live execution path. |
| Status and fills | Partial | Paper order status and fill fields are normalized through client-order lookup and paper reconciliation. This is not live reconciliation. |
| Cancel and replace | Unsupported in Stakes | The gateway has no cancel or replace operation, so the fallback cannot claim a complete order lifecycle. |
| Idempotency | Supported in paper | The gateway looks up `client_order_id` before submitting a paper order. The API paper-order store also deduplicates the same key. |
| Paper/live separation | Supported | Paper and real credentials and URLs are separate. The paper gateway rejects `real` mode. |
| Rate limits | Partial | Provider status codes such as `429` are preserved in safe errors. Retry-After, backoff, circuit breaking, and provider rate telemetry are not implemented. |

## Risks and limitations

- Paper buying power, fills, and order behavior can differ from live behavior.
- Alpaca market-data feed access can affect freshness and availability. Historical
  bars are not proof of a current quote.
- Provider order updates are asynchronous. Polling an order is not a complete
  execution audit trail.
- A live pilot still needs explicit account and portfolio truth, risk-limit
  enforcement, kill-switch behavior, approval, audit, cancel/replace, and
  reconciliation gates.
- No smoke report may contain API keys, API secrets, access tokens, or raw
  provider payloads.

## Safe fallback gate

The fallback decision is `no_go` for live execution and `go` only for paper or
reference validation. Re-open live validation after the missing order lifecycle,
quote freshness, rate-limit handling, and production safety controls are
implemented and tested.

Official provider references:

- [Alpaca Trading API](https://docs.alpaca.markets/docs/trading-api)
- [Latest stock quotes](https://docs.alpaca.markets/us/reference/stocklatestquotes-1)
- [Delete order by ID](https://docs.alpaca.markets/us/v1.4.2/reference/deleteorderbyorderid-1)
- [Replace order by ID](https://docs.alpaca.markets/us/reference/patchorderbyorderid-1)
