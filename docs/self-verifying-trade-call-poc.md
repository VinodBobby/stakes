# Self-Verifying Trade Call POC Requirement

Source requirement: `/Users/vinod.valluri/Downloads/self_verifying_trade_call_triggerer_requirements.md`

## Product Summary

Build a POC that turns a ticker into a verified decision-support trade call using the existing Stakes architecture. The POC should run multiple specialized analysis roles, synthesize a proposed call, independently verify the data and calculations, and only surface a `BUY_CALL`, `SELL_CALL`, `NO_TRADE`, or `DATA_REJECTED` result after verification completes.

The value is not the number of agents. The value is that a call cannot reach the user unless the source data, indicators, stop, targets, and risk/reward math are reproducible and traceable.

## Existing Architecture Fit

The POC should reuse the current service boundaries:

- `apps/web`: show verified calls, failed checks, and prompt-only actions.
- `apps/api`: own account-scoped routes, request validation, RBAC, audit events, and broker/AI secrets.
- `apps/worker`: run the analysis and verification job through Redis-backed worker flow.
- Postgres: persist run lineage, job state, provider metadata, decision payloads, and audit events.
- Alpaca adapters: provide equities asset validation, paper account context, and market/historical bars where available.
- Existing paper order flow: remain downstream of a verified call and require explicit user approval.

The POC should not introduce a separate agent runtime, new queueing technology, browser-side broker calls, or live-money automation.

## Product Owner Requirement

As a platform user, I want Stakes to analyze a stock ticker with multiple specialized validators and only prompt me with a buy, sell, no-trade, or rejected call when the platform can prove the call is based on fresh data, reproducible indicators, a logical entry, a structural stop, defensible targets, and risk/reward that clears my account policy.

## POC Scope

### In Scope

- Single ticker analysis for US equities or ETFs already accepted by the Alpaca asset validation boundary.
- `swing` timeframe only, using daily bars and optional hourly context where existing data support is available.
- Long-only stock/cash behavior aligned with the current Stakes strategy model.
- `BUY_CALL` for a potential long entry or allocation increase.
- `SELL_CALL` for reducing or exiting an existing long position to cash.
- `NO_TRADE` when conditions are mixed, late, too risky, or fail risk/reward.
- `DATA_REJECTED` when required data or verification fails after retries.
- Deterministic technical and risk calculations.
- Optional AI-generated explanation after deterministic checks pass, with claims constrained to verified evidence.
- Dashboard prompt/action to create an existing paper order preview after user approval.
- Full source trace, failed-check trace, and audit event recording.

### Out of Scope

- Autonomous live trading.
- Automatic paper order submission without explicit approval.
- Short selling, options, margin, crypto, leveraged ETF signals, or penny-stock expansion.
- Full fundamentals, news, social, macro, and sector-provider integration unless a source adapter already exists.
- Slack, email, Telegram, or webhook alerts for the first POC.
- A new distributed swarm platform.

## Call Semantics

`BUY_CALL` means a verified long setup is present and the user may choose to generate a paper order preview.

`SELL_CALL` means a verified exit or reduction setup is present for an existing long/cash strategy. It must not mean opening a short position while account risk policy has `no_shorting=true`.

`NO_TRADE` is the preferred safe result when indicators conflict, risk/reward is below threshold, the setup is extended, event risk is unknown, or the current price is outside the trigger zone.

`DATA_REJECTED` means the system could not verify required data, source timestamps, or calculations.

## POC Flow

1. User submits a ticker and risk settings from an account-scoped route.
2. API validates account access, ticker shape, risk settings, and account policy.
3. API creates a queued run and enqueues an existing worker job, preferably `strategy_validation` with a `verified_trade_call` payload subtype.
4. Worker planner creates a checklist and agent task plan.
5. Worker runs specialized analysis roles against a shared source snapshot.
6. Signal synthesis creates a proposed call.
7. Verifier independently recalculates indicators and risk/reward, validates timestamps and source traceability, and rejects unsupported claims.
8. Failed fields are retried through the existing worker retry pattern up to the configured max attempts.
9. Final payload is persisted as a decision-support artifact and surfaced in the dashboard.
10. User may request a paper order preview through the existing order preview flow; paper submission still requires the existing explicit approval path.

## POC Agent Roles

These are worker roles inside the existing service, not separate services.

| Role | POC responsibility | First source of truth |
| --- | --- | --- |
| Planner | Build checklist, required fields, and rejection rules | Request payload, risk policy |
| Market Data | Validate asset, fetch latest available price/bar context, record metadata | Alpaca adapters, provider request metadata |
| Technical | Calculate trend, moving averages, RSI, ATR, support/resistance, trigger zone | Deterministic Python functions |
| Risk | Calculate stop, targets, risk per share, reward, position-size hints | Deterministic Python functions, risk policy |
| Synthesis | Propose `BUY_CALL`, `SELL_CALL`, `NO_TRADE`, or `DATA_REJECTED` | Agent outputs |
| Verifier | Recompute calculations, validate source timestamps, block unsupported output | Independent deterministic checks |
| Explanation | Produce concise thesis, contrary thesis, and risks | Verified payload only |

Fundamental, news, sector, and macro roles should be represented as `NOT_CONFIGURED` in the POC unless the required data source is available. Their absence must lower confidence or force `NO_TRADE` when the user requires those checks.

## Verification Rules

A final actionable call must pass:

- Asset is validated and tradable by the backend adapter.
- Latest price/bar data exists and is within the account freshness tolerance.
- Indicator calculations are reproducible.
- Entry is near a structural trigger, not an arbitrary percentage.
- Stop loss is tied to support, resistance, swing level, VWAP, moving average, or ATR-adjusted invalidation.
- Targets are tied to structure, measured move, or R-multiple.
- Risk/reward meets the request and account policy.
- Position-size hint does not violate account risk policy.
- No policy gate blocks the call.
- Every final numeric field has a source or derivation record.
- AI explanation contains no claim outside the verified payload.

If any hard check fails after max retries, the final result must be `NO_TRADE` or `DATA_REJECTED`.

## Persistence Approach

For the POC, avoid adding the large table set from the source document.

Reuse existing Postgres concepts first:

- `worker_jobs` for queued/running/completed analysis state.
- `decision_runs` for input snapshots and final decision payloads.
- `provider_requests` for provider request metadata and data freshness trace.
- `audit_events` for run creation, verification result, prompt creation, and blocked outcomes.
- `account_settings` and `risk_policy_versions` or current risk-policy responses for account-level thresholds.
- `order_previews` and `paper_orders` only after the verified call is converted into the existing explicit approval flow.

If the POC proves useful, add dedicated `trade_call_runs`, `trade_call_agent_outputs`, and `trade_call_verification_passes` tables later. Do not add them for the first POC unless querying `decision_runs` becomes too awkward.

## API Shape

Recommended POC endpoints:

```text
POST /accounts/{platform_account_id}/trade-calls
GET  /accounts/{platform_account_id}/trade-calls
GET  /accounts/{platform_account_id}/trade-calls/{run_id}
POST /accounts/{platform_account_id}/trade-calls/{run_id}/paper-preview
```

The paper-preview endpoint should call the existing order preview logic or a thin adapter around it. It must not submit an order.

## Request Shape

```json
{
  "ticker": "NVDA",
  "timeframe": "swing",
  "strategy_type": "long_only",
  "minimum_rr": 2.0,
  "risk_per_trade_pct": 0.5,
  "avoid_earnings_window": true,
  "max_spread_pct": 0.5,
  "minimum_liquidity": 1000000,
  "require_human_approval": true
}
```

## Response Shape

```json
{
  "run_id": "tc-nvda-20260621",
  "ticker": "NVDA",
  "status": "completed",
  "final_call": "NO_TRADE",
  "direction": null,
  "current_price": 0.0,
  "entry_zone": null,
  "targets": [],
  "stop_loss": null,
  "risk_reward": null,
  "confidence_score": 42,
  "score_breakdown": {
    "technical": 12,
    "risk_reward": -10,
    "source_quality": 8,
    "total": 10
  },
  "verification": {
    "status": "PASS",
    "passes_completed": 2,
    "failed_items": [],
    "blocked_reason_codes": ["RISK_REWARD_BELOW_MINIMUM"]
  },
  "sources": [],
  "trade_thesis": [],
  "contrary_thesis": [],
  "prompt_actions": []
}
```

For `BUY_CALL` or `SELL_CALL`, `prompt_actions` may include `create_paper_preview` only when the call is verified and account policy allows it.

## UI Requirement

Add a compact "Verified Trade Calls" surface to the operational dashboard:

- Ticker, final call, confidence, verification status, and timestamp.
- Entry, stop, targets, and risk/reward when actionable.
- Failed checks and reason codes when rejected.
- Source trace summary.
- Button to create paper preview only when verified and allowed.
- Clear distinction between decision-support prompt and order execution.

The UI must not use language implying guaranteed profit, certainty, or financial advice.

## Safety Requirements

- Keep all market data, broker, and AI calls behind the API or worker.
- Respect account access and RBAC on every route.
- Keep `paper_only`, `no_shorting`, `no_options`, and kill-switch behavior intact.
- Never create live orders from this POC.
- Never auto-submit paper orders from this POC.
- Persist audit events for completed, rejected, and prompted calls.
- Store provider metadata and hashes, not raw provider secrets or unnecessary raw payloads.

## Acceptance Criteria

- A user can request a verified trade call for one ticker.
- The run is account-scoped and visible through API and dashboard.
- The worker performs planner, market, technical, risk, synthesis, and verifier roles.
- Technical indicators and risk/reward are deterministic and unit tested.
- A failed verification produces `NO_TRADE` or `DATA_REJECTED`, not an actionable call.
- The result includes source trace, freshness status, failed checks, thesis, contrary thesis, and risk notes.
- `SELL_CALL` does not imply shorting.
- A verified actionable call can prompt an existing paper order preview, but cannot submit an order.
- Audit events record run creation, verification outcome, and preview prompt creation.

## Suggested Implementation Slices

| Slice | Status | Scope | Acceptance |
| --- | --- | --- | --- |
| `TRADE-CALL-CONTRACTS` | Implemented in first POC slice | Pydantic and TypeScript/Zod contracts for request, result, verification, source trace, agent outputs, and prompt actions. | API and shared contracts expose typed trade-call payloads. |
| `TRADE-CALL-DETERMINISTIC-ENGINE` | Implemented in first POC slice | Static/offline market fixtures, deterministic moving average, RSI, ATR, support/resistance, stop, targets, risk/reward, synthesis, and verification behavior. | Unit tests cover verified buy, verified sell-to-cash, no-trade, and data-rejected outcomes. |
| `TRADE-CALL-API` | Implemented in first POC slice | Account-scoped create/list/detail routes under `/accounts/{platform_account_id}/trade-calls`. | API test can create a verified run, fetch detail, and list runs. |
| `TRADE-CALL-WORKER-JOB` | Implemented worker side | Adds `VerifiedTradeCallJob` metadata, a `verified_trade_call` payload subtype on the existing `strategy_validation` queue, worker payload validation, and worker handler result materialization into `worker_jobs.result`. | Worker accepts valid trade-call jobs idempotently through existing request keys and rejects invalid payloads before any execution path. |
| `TRADE-CALL-PERSISTENCE` | Implemented API store | Persist run input/output through existing `decision_runs` first; `STAKES_TRADE_CALL_STORE=postgres` switches API create/list/detail to the durable store while local auth/tests keep memory storage. | Runs survive process restart without introducing duplicate product tables. |
| `TRADE-CALL-API-QUEUE-PRODUCER` | Implemented behind config | `STAKES_TRADE_CALL_CREATE_MODE=queued` switches API create to enqueue a `verified_trade_call` worker job and return queued state while `sync` remains the default. | API can create a queued run without performing synchronous analysis. |
| `TRADE-CALL-VERIFIER-AUDIT` | Implemented audit trail | Record a `decision.evaluated` audit event for every API-created trade call with succeeded, blocked, or failed outcome and verifier reason codes. | Every rejected/actionable call has a source trace and audit event. |
| `TRADE-CALL-VERIFIER-RETRIES` | Implemented worker side | Add retry handling around failed worker verifier fields while treating malformed verified-call payloads as final. | Retry behavior stays behind worker execution instead of synchronous API calls. |
| `TRADE-CALL-PAPER-PREVIEW-PROMPT` | Implemented API prompt | Convert a verified actionable call into the existing supervised paper order preview flow. | No paper order is submitted; preview still requires explicit approval. |
| `TRADE-CALL-DASHBOARD` | Implemented web dashboard | Dashboard table/detail panel for calls, failed checks, source trace, agent outputs, targets, and prompt actions. | UI distinguishes decision-support calls from order execution. |

## Product Decision

Proceed with a POC that validates the self-verifying loop against current Stakes primitives. Do not build the full source-document platform yet. The first milestone should prove that a single verified ticker call can be produced, rejected, audited, and optionally converted into a supervised paper preview without weakening existing safety boundaries.

## Next Phase

The POC slices above run on static demo fixtures. Outside demo mode every call is `DATA_REJECTED`, and the verifier flags for freshness, traceability, and reproducibility are fixed values rather than computed checks. The [Recommendation Engine Design](recommendation-engine-design.md) replaces the fixture path with stored daily indicator rows, adds setup-based entry plans, a daily scan, holdings repositioning, and outcome calibration, and keeps the call semantics and approval boundaries defined here.
