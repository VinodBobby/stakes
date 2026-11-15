# Recommendation Engine Design

Status: approved direction, implementation in progress through the slices at the end of this document.

## Purpose

Turn Stakes from a single-ticker trade-call POC into a daily recommendation engine that:

- Scans a defined stock universe after each trading session.
- Proposes conditional entry plans with structural triggers, invalidation levels, and targets.
- Reviews existing holdings and proposes repositioning: hold, add, trim, exit, or raise stop.
- Adapts to market movement through a market regime gate.
- Measures its own outcomes so confidence comes from evidence instead of constants.

Every output stays decision support. Paper orders still flow through the existing order preview and explicit approval path. Nothing in this design places, stages, or modifies orders automatically.

## Source Methodology

The rules in this design are taken from the investment skills in the `skills` repository (`skills/` directory). The skills describe how an analyst should work; this design encodes those rules as deterministic worker code.

| Skill | Rules adopted |
| --- | --- |
| `stock-scanner-analyst` | Reproducible scans with recorded universe, filters, exclusions, and match count. Scanner hits are candidates, not signals. Finalists get conditional plans with trigger, entry zone, invalidation, targets, and review horizon. |
| `stock-scanner-analyst/references/trade-plan-method.md` | Reward/risk formulas, conservative entry endpoints, risk-budget share sizing, relative risk labels, confidence labels, and no numeric probabilities without a described model or backtest. |
| `equity-research` | Fundamental claims must be sourced, dated, and labeled as reported, estimated, or calculated. Analysis stays separate from a trading decision. |
| `portfolio-strategy` | Allocation targets carry permissible ranges. Policy changes are distinct from trades that maintain an existing policy. |
| `portfolio-maintenance` | Drift is measured against ranges, cash flows are used before trades, and sales are routed through tax review before a combined recommendation. |
| `investment-tax-planning` | Lot selection, holding-period effects, and wash-sale checks across accounts. Missing lot data makes a result conditional, never clear. |
| `portfolio-review/references/handoff.md` | Each analysis role returns a structured record: status, confidence, data as-of times, proposed actions with stable IDs, missing inputs, and open questions. |
| `investment-research` investor profiles | Optional ranking lenses, only when a fundamentals source is connected. |

## Design Principles

1. **Deterministic levels.** Entry, stop, targets, size, and every ranking input are computed by Python functions over stored, hashed inputs. The verifier recomputes them independently.
2. **AI explains, never decides.** AI jobs may write the thesis, contrary thesis, and sourced company diligence. They may lower confidence or add open questions. They cannot change a level or raise a call to actionable.
3. **Never claim a check that did not run.** Unavailable inputs are reported as `NOT_CONFIGURED` or `missing_inputs` and lower confidence. Verification flags are computed, not constants.
4. **Visible criteria, no hidden composite score.** Rankings sort on named columns that the UI shows. Confidence uses the lower, medium, and higher labels from the trade-plan method.
5. **Probabilities only from evidence.** A numeric hit rate appears only when the outcome tracker or a LEAN backtest of the same rule supports it, with its sample size.
6. **Existing boundaries hold.** Worker computes, API authorizes and serves, web renders. Redis queues, Postgres persistence, audit events, kill switch, `paper_only`, `no_shorting`, and `no_options` stay intact.
7. **Long-only stock and cash.** `SELL_CALL` and `EXIT` mean reduce or move to cash. No short exposure.

## Current State And Gaps

The existing pieces are the right skeleton: the verified trade-call contract, `decision_runs`, worker queues, the automation scheduler, the LEAN optimizer, the order preview gate, and notifications. The signal layer under them is placeholder code.

| Area | Current behavior | Location |
| --- | --- | --- |
| Trade-call data | Returns `DATA_REJECTED` outside demo mode; demo uses three fixed tickers and a frozen clock. | `apps/api/app/trade_calls.py` (`build_trade_call`, `TRADE_CALL_MARKET_FIXTURES`, `_timestamp`) |
| Verifier | `data_freshness`, `source_traceability`, and `calculation_reproducibility` are hardcoded `PASS`; agent outputs are fixed strings. | `apps/api/app/trade_calls.py` (`build_trade_call`, `_agent_outputs`) |
| Indicators | `sma_50` averages whatever candles exist; RSI is computed but unused. | `apps/api/app/trade_calls.py` (`_market_metrics`) |
| Entry logic | Breakout-only; entry zone is a fixed percentage around current price; `SELL_CALL` scored with short reward/risk math. | `apps/api/app/trade_calls.py` (`_propose_call`, `_entry_zone`) |
| Event risk | `avoid_earnings_window` is accepted and never read. | `apps/api/app/schemas.py` (`CreateTradeCallRequest`) |
| Confidence | Fixed constants per call type. | `apps/api/app/trade_calls.py` (`_score_breakdown`) |
| Worker trade-call job | Validates the payload only; computes nothing. | `apps/worker/app/trade_calls.py` |
| Repositioning | Paper cycle rebalances to target whenever the gap exceeds $0.01, with no market input or tolerance band. | `apps/worker/app/automation/execution.py` (`evaluate_paper_cycle`) |
| Decision signals | `SingleStockDecisionSignal` defaults to an active entry signal. | `apps/api/app/decisions.py` |
| Ingestion | `data_ingestion` is in the job contract with no handler. | `apps/worker/app/jobs.py`, `apps/worker/app/consumer.py` |
| Calendar | Scheduler windows are UTC days; no session calendar or clock. | `apps/worker/app/automation/scheduler.py` |
| Data feed | Bars and quotes use the IEX feed, whose volume is a small fraction of consolidated volume. Share-volume liquidity thresholds measured on IEX reject most real candidates. | `apps/worker/app/alpaca.py`, `apps/api/app/alpaca.py` |

## Target Architecture

```mermaid
flowchart LR
  Cal["Market session gate"] --> Ingest["data_ingestion: daily bars"]
  Ingest --> Feat["market_daily_features"]
  Feat --> Regime["market_regime_snapshots"]
  Regime --> Scan["market_scan"]
  Feat --> Scan
  Scan --> Calls["verified trade calls per finalist"]
  Feat --> Hold["holdings_review per account"]
  Regime --> Hold
  Hold --> Tax["tax gate"]
  Calls --> Plans["trade_plans"]
  Tax --> Plans
  Plans --> PreOpen["pre-open gap check"]
  PreOpen --> Notify["notifications and approval queue"]
  Plans --> Outcome["plan outcome tracker"]
  Outcome --> Calib["setup hit rates by regime"]
  Calib --> Scan
```

### Service Ownership

| Service | Responsibility |
| --- | --- |
| `apps/worker` | Session gate, ingestion, indicators, regime, scans, trade-call computation, holdings review, tax gate, outcome tracking, AI explanation jobs. |
| `apps/api` | Account-scoped read routes for scans, plans, and reposition proposals; manual scan and trade-call requests; conversion of a plan into the existing order preview flow; audit events. |
| `apps/web` | Daily scan view, plan detail with levels and evidence, holdings review with proposed actions, approval prompts. |
| `packages/contracts` | Request and response schemas for scans, plans, regime, and reposition proposals. |

### Daily Schedule

All times are US/Eastern and gated by the market session calendar. Holidays skip the run; half-days shift the post-close run to 30 minutes after the early close.

| Time | Job | Output |
| --- | --- | --- |
| Close + 30 min | `data_ingestion` (daily bars for the universe) | `market_daily_features` rows for the session |
| After ingestion | Regime computation inside `data_ingestion` | `market_regime_snapshots` row |
| After regime | `market_scan` per account | `scan_runs` with ranked candidates, then one verified trade call per finalist |
| After regime | `holdings_review` per connected account | Reposition proposals with tax gate results |
| 09:00 | Pre-open check | Plans marked `ARMED`, `GAPPED_ABANDON`, `INVALIDATED`, or `EXPIRED`; notifications for `ARMED`, `GAPPED_ABANDON`, and `INVALIDATED` |
| Plan horizon | Outcome tracker | Plan outcome rows feeding calibration |

Implemented in STAKES-68:

- After ingestion, the hook publishes the market scans, one `holdings_review` per active connected account of each recommendations-enabled account, and one `plan_outcomes` run per account with plans that have no outcome. Outcome tracking continues for an account's open plans after it disables recommendations, so the evidence record stays complete. The pre-open check and its plan alerts likewise continue for those open plans until each plan closes.
- The pre-open check runs between 09:00 ET and the session open. A missed window is not caught up because the check reads pre-market quotes. The latest quote mid stands in for the open, and quotes older than `STAKES_PRE_OPEN_MAX_QUOTE_AGE_MINUTES` (default 30) are skipped as stale. The gap rule uses the previous session's ATR 14 and is skipped, and reported as a missing input, when that row is absent. Expiry needs no quote; after the open only expiry is applied. An `ARMED` plan is not returned to `WAITING` before the open, because that decision is close-based.
- Pre-open events carry their own reason codes (`PRE_OPEN_ENTERED_ENTRY_ZONE`, `PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE`, `PRE_OPEN_BELOW_INVALIDATION`, `PRE_OPEN_PLAN_EXPIRED`). Outcome tracking places an event with one of these codes on the session of its own ET date when that date is a trading day; every other event before 09:30 ET still belongs to the previous session.
- Plan and `EXIT`/`TRIM` notifications are broadcasts on the account's `system.strategy_alerts` list, so the notification fan-out applies each recipient's preferences. Each plan event and each proposal state notifies once.

## Components

### Market Session Calendar

The worker determines trading sessions, early closes, and holidays from Alpaca's calendar and clock endpoints, with the existing in-code US holiday rules in `apps/worker/app/alpaca.py` as the offline fallback. The scheduler uses session dates, not UTC days, for daily tick windows.

### Daily Ingestion And Indicator Rows

`data_ingestion` fetches daily bars for the universe in batches and writes one derived row per symbol per session. Indicator functions live in the shared Python package `packages/market-signals` (`stakes_market_signals`) so the API and worker compute identical values.

Refetching is not a reliable way to reproduce a stored value: Alpaca rewrites adjusted historical bars after splits and dividends, so a later fetch can legitimately differ. Each calculation therefore keeps the exact normalized bars it used:

- `market_input_snapshots` stores one immutable, content-addressed series per symbol window: canonical OHLCV for the sessions used, with provider, feed, adjustment, first and last session, bar count, and format version. The key is the sha256 of the canonical series, so identical inputs are stored once and the SPY window is shared by every row of a session.
- Each feature row references its own series snapshot and, when relative strength is computed, the benchmark snapshot. The verifier recomputes from these snapshots. A fresh fetch is used only to detect provider revisions, which are reported rather than treated as calculation errors.
- Snapshots are retained at least as long as any decision, plan, or outcome references the feature row. Moving older snapshots to object storage with a Postgres reference is an option once volume warrants it.

Each `market_daily_features` row carries:

- Session date, symbol, feed, adjustment, computed-at time, the combined input hash, the series and benchmark snapshot hashes, a deterministic request fingerprint, and the `X-Request-ID` values Alpaca returned for the requests that supplied the symbol's and benchmark's bars.
- Close, true SMA 20, SMA 50, SMA 200 (null when history is insufficient, never approximated).
- ATR 14, ATR as a percent of close, RSI 14 (Wilder smoothing).
- 20-session average share volume and dollar volume.
- 52-week high and low, recent swing high and low.
- 20- and 60-session return and relative strength versus SPY. Relative strength uses SPY closes on the same two session dates as the symbol's return; when SPY lacks either date, relative strength is null.
- A `data_status` of `fresh`, `stale`, `incomplete`, or `missing`.

Scheduling and session rules:

- Only completed sessions are ingested: the session must be on the calendar and its close plus the configured delay must have passed. This applies to explicitly requested dates as well as scheduled runs, so an intraday daily bar is never stored as `fresh`.
- The scheduler looks back over recent completed sessions and enqueues every one that has no feature rows, oldest first, so sessions missed during worker downtime are caught up.
- Publishing a job and recording its deduplication marker happen in one atomic Redis operation, so a failed publish never suppresses a later attempt.

Market reference tables follow the `market_data_cache_index` precedent: shared data with a nullable `platform_account_id`. Account-specific universes and all recommendation outputs are account-scoped.

### Universe

The scan universe is the union of:

1. A platform default universe stored as a symbol universe (liquid US ETFs and large-cap equities), maintained as configuration.
2. Account watchlists.
3. Symbols currently held in the account's connected financial accounts, which are always reviewed.

A broad all-market screener is out of scope until the data feed and storage plan support it.

### Data Feed Policy

Every feature row records its feed. Liquidity thresholds are defined per feed and expressed as dollar volume. When the feed is IEX, liquidity and spread checks are labeled as IEX-derived and cap confidence at medium. Moving to the consolidated SIP feed is an open decision.

### Market Regime

`market_regime_snapshots` classifies each session as `risk_on`, `neutral`, or `risk_off` from:

- SPY close relative to its SMA 50 and SMA 200.
- The share of the universe closing above its SMA 50.
- SPY 20-session realized volatility percentile over the trailing year.

Regime effects:

| Regime | Effect |
| --- | --- |
| `risk_on` | Normal rules. |
| `neutral` | Minimum reward/risk raised by 0.5; size multiplier 0.75. |
| `risk_off` | No new entries; holdings review only proposes trims, exits, and stop raises; size multiplier 0. |

### Market Scan

`market_scan` reads feature rows and the regime and records, per run:

- Universe ID and symbol count, session date, feed, and regime.
- Hard filters with their values, exclusions with reason codes, and match count.
- Ranked candidates with every ranking column.

Filters are never relaxed to fill the list. Finalists, capped per run, are sent to the verified trade-call job with the `scan_run_id` attached.

Ranking columns, in sort order: setup type present, 60-session relative-strength percentile within the universe, reward/risk to T1, ATR percent, dollar volume, event flag.

### Setups And Trade Plans

Each actionable call names a setup type. Every setup defines a trigger, an entry zone, an invalidation level, and a target basis.

| Setup | Trigger | Entry zone | Invalidation |
| --- | --- | --- | --- |
| `breakout_base` | Close above the base high with relative volume at least 1.5 and ATR contraction during the base | Base high to base high + 0.5 ATR | Below the base midpoint or base high - 1 ATR, whichever is higher |
| `pullback_trend` | Close > SMA 50 > SMA 200, low within 0.5 ATR of SMA 20 or SMA 50, RSI 40 to 55, then a close above the prior session high | Prior session high to + 0.3 ATR | Below the pullback swing low - 0.25 ATR |
| `reclaim` | A close below support followed within 3 sessions by a close back above support | Support to support + 0.5 ATR | Below the failed breakdown low |

Rules for every setup:

- **Extension block:** no new entry when (close - SMA 20) / ATR exceeds 2.5.
- **Gap rule:** abandon when the open is more than 1 ATR above the top of the entry zone.
- **Targets:** T1 is the nearest structural resistance (prior swing high or 52-week high). T2 is a measured move. When neither exists, targets are labeled R-multiples, or reward/risk is omitted.
- **Reward/risk:** computed from the top of the entry zone, the conservative endpoint.
- **Size hint:** floor(equity x `risk_per_trade_pct` / (entry - stop)), capped by `max_single_position_pct`, the cash buffer, and the strategy allocation limit in `apps/api/app/risk.py`, then multiplied by the regime size multiplier.
- **Event check:** `avoid_earnings_window` is enforced when an earnings source is configured. Without one, the event check is `NOT_CONFIGURED` and confidence is capped at lower.
- **Review horizon:** each plan carries `valid_until`; an unfilled plan expires at that date.

Plans are created only after the setup trigger is met, so the two open states describe where price is relative to the entry zone. Plan states: `WAITING` (trigger met, close outside the entry zone; above it at creation, above or below it after a later session, reported as `PRICE_ABOVE_ENTRY_ZONE` or `PRICE_BELOW_ENTRY_ZONE`), `ARMED` (trigger met, close inside the entry zone), `GAPPED_ABANDON`, `EXPIRED`, `INVALIDATED`, `CONVERTED` (turned into a buy order preview by the user).

### Holdings Review And Repositioning

For every held symbol, `holdings_review` assigns one state:

| State | Condition |
| --- | --- |
| `EXIT` | Close below the plan invalidation level, or below SMA 50 with the 60-session relative-strength percentile under 40 |
| `TRIM` | Target hit, weight above the upper band, or close more than 3 ATR above SMA 20 |
| `RAISE_STOP` | Trailing stop at the highest close since entry - 3 ATR; never lowered |
| `ADD` | A valid `pullback_trend` setup and weight below the lower band |
| `HOLD` | None of the above |

Tolerance bands come from the strategy policy: target plus or minus the larger of 5 percentage points or 25 percent of the target. Inside the band no rebalance is proposed. Incoming cash is applied before any sale.

This replaces the rebalance-on-any-gap behavior in `evaluate_paper_cycle`. The cycle evaluates the proposal; it does not submit orders outside the existing approval path.

### Tax Gate

Every `EXIT` and `TRIM` proposal passes a tax gate that reports:

- Proposed lots and their short-term or long-term gain or loss.
- Lots within 30 days of becoming long-term.
- Wash-sale exposure: purchases of the same symbol within 30 days before or after, across the household's connected accounts and dividend reinvestments, from account activity data.

Missing lot or activity data makes the result `conditional`. The gate never reports a sale as clear without the required data.

### Role Records

The fixed `agent_outputs` strings are replaced by role records modeled on the portfolio-review handoff contract:

```json
{
  "role": "technical",
  "status": "complete",
  "confidence": "medium",
  "data_as_of": {"alpaca_bars_iex": "2026-11-10T21:00:00Z"},
  "proposed_actions": [{"id": "technical-1", "action": "buy", "security": "MSFT"}],
  "missing_inputs": ["earnings_calendar"],
  "open_questions": [],
  "reason_codes": ["SETUP_PULLBACK_TREND"]
}
```

`status` is `complete`, `conditional`, or `blocked`. A `blocked` role makes the call `NO_TRADE` or `DATA_REJECTED`. Action IDs stay stable so the tax gate result can be matched to the final proposal.

### Confidence And Risk Labels

- **Risk label** (`lower`, `moderate`, `higher`) is relative to the other candidates in the same scan, driven by ATR percent, liquidity, event exposure, and distance to invalidation.
- **Confidence label:**
  - `higher`: fresh consolidated data, setup and regime agree, no missing checks.
  - `medium`: one gap, mixed signals, or IEX-derived liquidity.
  - `lower`: stale data, an unconfigured event check, thin liquidity, or unverified assumptions.
- **Numeric hit rate:** shown only when calibration has at least 50 closed plans for the setup and regime, as "T1 before stop: X%, n = N".

### Outcome Tracking And Calibration

Each plan records its outcome at expiry or exit: `t1_hit`, `t2_hit`, `stopped`, `expired`, or `abandoned`, with maximum favorable and adverse excursion. Calibration aggregates outcomes by setup type and regime. LEAN backtests of the same setup rules, run through the existing optimizer, provide the prior until live outcomes reach the minimum sample.

Implemented in STAKES-60 (`stakes_market_signals.outcomes`, worker job `plan_outcomes`):

- Entry is the top of the entry zone. A close-based activation enters at the close of its session, and that bar is excluded from excursions. A pre-open activation (STAKES-68 `PRE_OPEN_*` reason codes) observed on its session's ET date enters before that session trades, at the same top-of-zone price, so that session's bar is evaluated for stop, targets, excursions, and holding time; a pre-open event observed on another date is scored like a close-based entry. The top-of-zone fill is optimistic when the session opens above the zone within the allowed gap, and conservative when it opens inside the zone. Before entry the plan's gap, invalidation, expiry, and zone rules are replayed over the stored bars, and a recorded plan event wins on the same session.
- A bar that touches both the stop and the next target counts the stop first and sets `ambiguous_bar`. A trade that reached T1 and is later stopped stays `t1_hit`. An entered plan is held for its setup's review horizon in sessions; reaching it without T1 is `expired`. Excursions are positive percentages from entry and R multiples of entry minus stop.
- `plan_outcomes` rows are immutable. Aggregates are stored in the `setup_calibration` table, not a view, because backtest priors have no outcome rows and both sources must share one shape. Live rows are account-scoped over a 365-day window of closed sessions; backtest rows are shared (`platform_account_id` null) and carry a reference to their optimizer trial. `n` counts every closed plan; `entered_n` counts entered plans only.
- `calibration_for_trade_call` returns a rate only at 50 entered plans, using live outcomes once they qualify and the backtest prior otherwise, never both pooled. `t1_before_stop_rate` and `stop_rate` are computed over entered plans; `fill_rate`, `expired_unfilled_rate`, and `abandoned_rate` are over all closed plans.
- The LEAN template `setup_rule_calibration` vendors `stakes_market_signals` so the backtest proposes and scores plans with the live functions. Only the trial using the versioned `SetupParameters` is stored as `backtest`. **No production LEAN executor is wired yet**, so no backtest rows exist. The calibration list response reports `backtestPrior: "NOT_CONFIGURED"` when no backtest rows are available.

### AI Jobs

`ai_generation` is implemented for two narrow purposes:

1. **Explanation:** input is the verified payload only. The prompt is built from the `stock-scanner-analyst` skill and trade-plan method. Output is validated against the role record schema, and any number not present in the payload is rejected.
2. **Finalist diligence (optional):** sourced company research following the `equity-research` skill, limited to cited filings and disclosures. It may lower confidence or add open questions only.

## Data Model

New tables in the application Postgres schema, managed by Alembic:

| Table | Scope | Purpose |
| --- | --- | --- |
| `market_input_snapshots` | Shared | Immutable, content-addressed normalized bar series used by feature calculations |
| `market_daily_features` | Shared, nullable `platform_account_id` | Derived indicators per symbol per session, referencing their input snapshots |
| `market_regime_snapshots` | Shared | Regime classification per session |
| `scan_runs` | Account | Scan parameters, filters, exclusions, match count, ranked candidates |
| `trade_plans` | Account | Plan levels, setup, state, `valid_until`, links to `scan_run_id` and `decision_runs` |
| `trade_plan_events` | Account | Append-only plan state transitions |
| `reposition_proposals` | Account | Holdings review states, band evaluation, tax gate results |
| `plan_outcomes` | Account | Outcome and excursion per closed plan |

Verified trade calls continue to persist in `decision_runs`.

## Job Contract Changes

| Job | Change |
| --- | --- |
| `data_ingestion` | Implement the handler; payload gains `universe_id` and `session_date`. |
| `market_scan` | New job name on the compute queue class. |
| `holdings_review` | New job name on the compute queue class. |
| `strategy_validation` (`verified_trade_call`) | Worker computes the full call instead of validating only; payload gains `scan_run_id`. |
| `ai_generation` | Implement the handler for explanation and diligence. |

New job names are added to `JobName` in `apps/worker/app/jobs.py`, the API producers, and `packages/contracts/src/index.ts` in the same change.

## Safety

- No order is placed, staged, or modified by any job in this design.
- Converting a plan or proposal into an order preview requires a user action through the existing preview route; submission still requires explicit approval.
- Kill switch, `paper_only`, `no_shorting`, `no_options`, and stale-data blocks are unchanged.
- Audit events are recorded for scan completion, plan creation, plan state transitions, reposition proposals, and conversions to previews.
- UI copy avoids language implying guaranteed returns or personalized financial advice.

## Out Of Scope

- Live-money automation and automatic paper submission.
- Short selling, options, margin, and leveraged ETF signals.
- Intraday and minute-bar strategies.
- A broad all-market screener before the feed and storage decisions are made.

## Open Decisions

| Decision | Options | Default until decided |
| --- | --- | --- |
| Market data feed | IEX (current, free) or SIP (consolidated, paid) | IEX with feed-labeled thresholds and capped confidence |
| Earnings calendar source | External provider or none | `NOT_CONFIGURED`, confidence capped at lower |
| Fundamentals source | SEC EDGAR filings, a paid provider, or none | None; investor-profile lenses disabled |
| Platform default universe | Size and membership | Liquid US ETFs plus a configured large-cap list |

Decided in STAKES-54: shared `data_ingestion` jobs run under the platform account named by `STAKES_MARKET_DATA_PLATFORM_ACCOUNT_ID` with `requested_by_user_id = "system"`, matching the automation scheduler. That account only owns the `worker_jobs` record; `market_daily_features` rows are stored with a null `platform_account_id`. Scheduling is disabled when the setting is empty.

## Delivery Slices

Slices are delivered in order. Slices 1, 2, and 5 are correctness work: without them, scanning ranks fixture data and the paper cycle keeps churning positions.

Plane tracking: parent work item STAKES-53, slices STAKES-54 through STAKES-62 in slice order, grouped in the "Recommendation Engine (Feature)" module of the Stakes project. Each work item holds the detailed implementation plan for its slice.

| # | Slice | Scope | Acceptance |
| --- | --- | --- | --- |
| 1 | `REC-MARKET-DATA-FOUNDATION` | Session calendar, `data_ingestion` handler, `market_input_snapshots` and `market_daily_features` migration and writer, feed labeling, missed-session catch-up | A daily ingestion run for a universe writes feature rows that recompute exactly from their stored input snapshots; SMA 200 is null with insufficient history; holidays skip; unit tests cover indicators and calendar. |
| 2 | `REC-TRADE-CALL-LIVE-ENGINE` | Trade calls read feature rows; fixtures and frozen clock removed from production paths; verifier recomputes indicators from the stored input snapshots and checks freshness | Non-demo trade calls produce verified results from stored features; verification flags reflect real checks; failures produce `NO_TRADE` or `DATA_REJECTED`. |
| 3 | `REC-SETUPS-AND-PLANS` | Setup types, structural entry zones, extension and gap rules, risk-budget sizing, event check, `trade_plans` with states | Each actionable call names a setup and its trigger, zone, invalidation, and targets with basis; extended or gapped setups are blocked; tests cover each setup. |
| 4 | `REC-REGIME-AND-DAILY-SCAN` | `market_regime_snapshots`, `market_scan` job, `scan_runs`, fan-out to trade calls | A scan run records universe, filters, exclusions, match count, and ranked candidates; regime changes entry rules and size. |
| 5 | `REC-HOLDINGS-REPOSITIONING` | Holding states, tolerance bands, tax gate, replacement of `evaluate_paper_cycle` rebalance logic, removal of default-true decision signals | Inside-band holdings propose no trade; exits and trims carry tax gate results; no order is created without approval. |
| 6 | `REC-ROLE-RECORDS-AND-LABELS` | Role records replace fixed agent outputs; visible ranking columns; risk and confidence labels | Every role reports status, data as-of, and missing inputs; no constant composite score remains. |
| 7 | `REC-OUTCOME-CALIBRATION` | `plan_outcomes`, outcome tracker, calibration aggregates, LEAN backtest prior | Closed plans record outcomes; hit rates appear only above the minimum sample. |
| 8 | `REC-DAILY-WORKFLOW-UI` | Pre-open gap check, plan state notifications, dashboard scan and holdings review views | Users see the daily scan, plan states, and reposition proposals, and can convert a plan into an order preview. |
| 9 | `REC-AI-EXPLANATION-DILIGENCE` | `ai_generation` handler for explanation and optional diligence using the skill prompts | AI output is schema-validated, contains no numbers outside the verified payload, and cannot change levels. |
