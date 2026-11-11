# Agent Feature Work Queue

This queue breaks the stock/cash strategy requirements into feature slices that multiple agents can claim without changing the existing architecture. The source requirement is:

`/Users/vinod.valluri/Downloads/reframed_stock_cash_strategy_requirements_with_confidence_alpaca.md`

## Working Rules

- Keep the existing architecture components and their responsibilities. Add code inside the current apps/packages only when needed.
- Claim one feature slice at a time by updating the status table before starting work.
- Avoid overlapping ownership. If two slices need the same file, coordinate before editing or wait for the first slice to land.
- Keep each slice complete across UI, API, contracts, jobs, tests, validation, and docs when that work is required by the feature.
- Remove or leave out code that is not part of the requirements or the claimed slice.
- After each completed slice, run relevant lint, tests, build, browser/API validation when applicable, then commit and push the branch.
- Update this document with branch, validation commands, and completion notes before handing off.

## Status Values

Use these values in the queue:

- `ready`: available for any agent to claim.
- `claimed:<branch>`: work is in progress on that branch.
- `blocked:<reason>`: waiting on another slice or external input.
- `in_review:<branch>`: implementation is pushed and ready for review.
- `merged`: feature has landed.

## Completed Foundation

| Slice | Status | Notes |
| --- | --- | --- |
| `PORTFOLIO-STATE-FOUNDATION` | `merged` | Current portfolio state, stock/cash positions, snapshots, API contracts, and UI foundation. |
| `SINGLE-STOCK-STRATEGY-BUILDER` | `merged` | Single-stock plus cash strategy creation/listing, validation contracts, API persistence, UI registry, and validation job foundation. |

## Feature Queue

| Priority | Slice | Status | Depends On | Primary Ownership | Acceptance Criteria |
| --- | --- | --- | --- | --- | --- |
| 1 | `TWO-STOCK-STRATEGY-BUILDER` | `merged` | `SINGLE-STOCK-STRATEGY-BUILDER` | Strategy API, contracts, strategy UI, validation tests | Supports exactly two stocks plus cash; validates target allocations sum to 100%; rejects shorts, margin, options, and more than two symbols; includes switch/cash-defense rule shape; UI can create and list two-stock strategies. |
| 2 | `DECISION-ENGINE-SINGLE-STOCK` | `merged` | `PORTFOLIO-STATE-FOUNDATION`, `SINGLE-STOCK-STRATEGY-BUILDER` | Decision API/module, contracts, tests, UI decision summary | Produces `BUY`, `HOLD_STOCK`, `SELL`, `HOLD_CASH`, `REBALANCE`, or `PAUSE`; includes current allocation, target allocation, drift, reason codes, confidence snapshot, and risk/data freshness status; does not create order intents when data or risk gates fail. |
| 3 | `CONFIDENCE-FOUNDATION` | `merged` | `SINGLE-STOCK-STRATEGY-BUILDER` | Confidence model/API, contracts, tests, strategy card UI | Tracks score, label, status, source, reason codes, limitations, and evidence links; stores append-only confidence history; shows latest confidence on strategy cards; caps AI initial confidence until validation evidence exists. |
| 4 | `ALPACA-ASSET-VALIDATION-GATEWAY` | `merged` | none | Alpaca gateway module, API validation path, tests | Validates symbols and tradability through an Alpaca adapter shape; normalizes asset metadata; records request metadata; avoids logging or storing raw secrets and raw provider payloads; has test doubles for local validation. |
| 5 | `PORTFOLIO-ALPACA-REFRESH` | `merged` | `PORTFOLIO-STATE-FOUNDATION`, `ALPACA-ASSET-VALIDATION-GATEWAY` | Portfolio refresh endpoint/job, gateway adapter, tests | Pulls paper account state and positions; normalizes stocks plus cash; marks stale or unreconciled state; stores only portfolio state and request metadata, not raw provider payloads. |
| 6 | `BACKTEST-LAB-SINGLE-STOCK` | `merged` | `DECISION-ENGINE-SINGLE-STOCK`, `ALPACA-ASSET-VALIDATION-GATEWAY` | Backtest API/job, contracts, tests, UI results | Pulls historical bars on demand; stores request metadata, input hashes, metrics, and result summaries; reports return, drawdown, turnover, time in cash, decision counts, and warnings; avoids persisting full OHLCV history. |
| 7 | `ORDER-PREVIEW-RISK-GATES` | `merged` | `DECISION-ENGINE-SINGLE-STOCK`, `CONFIDENCE-FOUNDATION`, `PORTFOLIO-STATE-FOUNDATION` | Order preview API/module, contracts, tests, UI preview | Generates deterministic paper order previews only when risk, confidence, data freshness, and account gates pass; includes projected allocation, estimated cash impact, and rejection reasons; does not submit orders. |
| 8 | `PAPER-ORDER-SUBMIT-RECONCILE` | `merged` | `ORDER-PREVIEW-RISK-GATES`, `ALPACA-ASSET-VALIDATION-GATEWAY` | Paper execution API/job, Alpaca adapter, tests, UI status | Submits paper orders only after explicit approval; uses deterministic client order IDs; reconciles status and fills; links every order to decision, confidence, risk gate, and user approval evidence. |
| 9 | `STRATEGY-COMPARISON` | `merged` | `BACKTEST-LAB-SINGLE-STOCK`, `CONFIDENCE-FOUNDATION` | Comparison API/UI, contracts, tests | Compares strategies by return, drawdown, turnover, time in cash, confidence, and warnings; supports sorting/filtering; keeps comparison derived from persisted result summaries. |
| 10 | `AUDIT-EVENTS-FOUNDATION` | `merged` | none | Audit event model/API helpers, tests | Records account-scoped audit events for strategy creation, validation, decisions, backtests, confidence changes, order previews, paper submissions, and Alpaca request metadata. |

## Recommendation Engine Queue

Source design: [Recommendation Engine Design](recommendation-engine-design.md). Slices are claimed in order; slices 1, 2, and 5 are correctness work and land before scan breadth is expanded.

Every slice has a Plane work item in the Stakes project under the parent [STAKES-53](https://app.plane.so/one-stakes/projects/0e9a128c-2587-4f7b-a63d-476557fa4fbf/issues/6300e488-1057-4357-9706-c41205f27b81) and the "Recommendation Engine (Feature)" module. The work item carries the full implementation plan, file references, acceptance criteria, and pickup checklist. Branches are named `STAKES-<n>-<slug>-<suffix>` and PR titles start with `STAKES-<n>:`.

| Priority | Slice | Plane | Status | Depends On | Primary Ownership | Acceptance Criteria |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `REC-MARKET-DATA-FOUNDATION` | STAKES-54 | `in_review:STAKES-54-rec-market-data-foundation-m3x8` | none | Worker ingestion, Alembic migration, worker tests | Session calendar gates daily runs, including explicit dates; `data_ingestion` writes `market_daily_features` rows with feed, input hash, Alpaca request IDs, and true SMA 20/50/200, ATR 14, RSI 14, dollar volume, 52-week range, and date-aligned relative strength versus SPY; each row references immutable input snapshots it recomputes from exactly; insufficient history yields nulls, not approximations; missed sessions are caught up. |
| 2 | `REC-TRADE-CALL-LIVE-ENGINE` | STAKES-55 | `ready` | `REC-MARKET-DATA-FOUNDATION` | Trade-call API module, worker trade-call job, tests | Non-demo trade calls compute from stored features; fixtures and the frozen clock are limited to demo mode; verifier flags come from real freshness, traceability, and recomputation checks against stored input snapshots. |
| 3 | `REC-SETUPS-AND-PLANS` | STAKES-56 | `ready` | `REC-TRADE-CALL-LIVE-ENGINE` | Setup engine, `trade_plans` migration, contracts, tests | Calls name a setup type with trigger, entry zone, invalidation, and targets with basis; extension and gap rules block entries; size hint follows the risk budget and policy caps; event check is enforced or reported `NOT_CONFIGURED`. |
| 4 | `REC-REGIME-AND-DAILY-SCAN` | STAKES-57 | `ready` | `REC-SETUPS-AND-PLANS` | Regime module, `market_scan` job, `scan_runs` migration, API read routes, contracts | Scan runs record universe, filters, exclusions, match count, regime, and ranked candidates with visible columns; finalists fan out to verified trade calls. |
| 5 | `REC-HOLDINGS-REPOSITIONING` | STAKES-58 | `ready` | `REC-MARKET-DATA-FOUNDATION` | `holdings_review` job, paper cycle evaluation, decision signals, tax gate, tests | Holdings get `HOLD`, `ADD`, `TRIM`, `EXIT`, or `RAISE_STOP`; tolerance bands prevent churn; exits and trims carry tax gate results; default-true decision signals are removed. |
| 6 | `REC-ROLE-RECORDS-AND-LABELS` | STAKES-59 | `ready` | `REC-TRADE-CALL-LIVE-ENGINE` | Trade-call contracts, API module, web trade-call panel | Role records replace fixed agent outputs; constant score breakdown removed; risk and confidence labels follow the design. |
| 7 | `REC-OUTCOME-CALIBRATION` | STAKES-60 | `ready` | `REC-SETUPS-AND-PLANS` | `plan_outcomes` migration, outcome tracker, LEAN prior, tests | Closed plans record outcomes and excursions; hit rates appear only above the minimum sample with the sample size. |
| 8 | `REC-DAILY-WORKFLOW-UI` | STAKES-61 | `ready` | `REC-REGIME-AND-DAILY-SCAN`, `REC-HOLDINGS-REPOSITIONING` | Pre-open check, notifications, web dashboard views | Users see the daily scan, plan states, and reposition proposals; plan state changes notify once; converting a plan opens the existing order preview flow. |
| 9 | `REC-AI-EXPLANATION-DILIGENCE` | STAKES-62 | `ready` | `REC-ROLE-RECORDS-AND-LABELS` | `ai_generation` handler, prompt assets, tests | AI output is schema-validated, introduces no numbers outside the verified payload, and cannot change levels or actionability. |

## Suggested File Boundaries

These are starting points, not permission to create unnecessary files.

| Area | Likely Files |
| --- | --- |
| Contracts | `packages/contracts/src/index.ts` |
| API schemas/routes | `apps/api/app/*.py` |
| API tests | `apps/api/tests/*.py` |
| UI | `apps/web/app/page.tsx`, `apps/web/app/globals.css` |
| Worker/jobs | Existing worker/job modules under `apps/worker` if present |
| Docs | `docs/*.md` |

## Parallel Work Guidance

- `ALPACA-ASSET-VALIDATION-GATEWAY` and `AUDIT-EVENTS-FOUNDATION` can run in parallel with strategy and decision work if file ownership is kept separate.
- Avoid having multiple agents edit `apps/web/app/page.tsx` at the same time. UI-heavy slices should sequence or split into clearly isolated sections.
- Contracts are a shared bottleneck. If two agents need `packages/contracts/src/index.ts`, one should land first or both should agree on the exact type additions before editing.
- API route files are also likely to conflict. Prefer one active agent per route/module.

## Validation Checklist

Run the subset that matches the touched area. Record commands and results in the slice notes.

| Change Type | Required Validation |
| --- | --- |
| TypeScript/contracts/UI | `pnpm -r lint`, `pnpm -r test`, `pnpm build` |
| Python API/job code | Existing Python lint command, existing Python test command, relevant API smoke checks |
| UI behavior | Local dev server plus browser validation for changed flows |
| API behavior | Endpoint smoke checks and focused tests |
| Docs or ignore-only changes | `git diff --check` |

## Slice Notes

Add one note per claimed slice.

```text
Slice:
Branch:
Owner:
Status:
Files changed:
Validation:
Notes:
```

```text
Slice: TWO-STOCK-STRATEGY-BUILDER
Branch: codex/two-stock-strategy-builder
Owner: Codex
Status: merged
Files changed: contracts, API schemas/routes, strategy builder module, API tests, Strategy Registry UI
Validation: pnpm -r lint; make lint-python; pnpm -r test; make test-python; pnpm build; browser validation on http://localhost:3000
Notes: Existing strategy endpoint now accepts single-stock and exactly two-stock plus cash requests. UI creates/lists two-stock relative-strength strategies with switch, cash-defense, and rebalance rule definitions.
```

```text
Slice: DECISION-ENGINE-SINGLE-STOCK
Branch: codex/single-stock-decision-engine
Owner: Codex
Status: merged
Files changed: contracts, API schemas/routes, decision engine module, API tests, Strategy Registry UI
Validation: pnpm -r lint; make lint-python; pnpm -r test; make test-python; pnpm build; browser validation on http://localhost:3000
Notes: Existing strategy endpoint family now exposes current single-stock decisions. Decision output includes action, allocation drift, reason codes, data/risk gate state, order-intent eligibility, and confidence snapshot.
```

```text
Slice: CONFIDENCE-FOUNDATION
Branch: codex/confidence-foundation
Owner: Codex
Status: merged
Files changed: contracts, API schemas/routes, confidence module, API tests, Strategy Registry UI, CSS
Validation: pnpm -r lint; make lint-python; pnpm -r test; make test-python; pnpm build; browser validation on http://localhost:3000
Notes: Strategy versions now include latest confidence. Confidence history endpoint returns append-only assessment history with AI initial cap, validation evidence, limitations, and reason codes.
```

```text
Slice: ALPACA-ASSET-VALIDATION-GATEWAY
Branch: codex/alpaca-asset-validation-gateway
Owner: Codex
Status: merged
Files changed: contracts, API schemas/routes, Alpaca gateway module, strategy validation path, API tests, Strategy Registry UI
Validation: pnpm -r lint; make lint-python; pnpm -r test; make test-python; pnpm build; browser validation on http://localhost:3000
Notes: Existing Alpaca module now exposes a testable asset validation adapter and endpoint. Strategy creation validates one/two stock symbols through the adapter, stores normalized asset metadata and request metadata only, and does not store raw provider payloads.
```

```text
Slice: PORTFOLIO-ALPACA-REFRESH
Branch: codex/portfolio-alpaca-refresh
Owner: Codex
Status: merged
Files changed: contracts, API schemas/routes, Alpaca gateway module, portfolio module, worker job metadata, API tests, worker tests, Connected Accounts UI, CSS
Validation: pnpm -r lint; make lint-python; pnpm -r test; make test-python; pnpm build; git diff --check; browser validation on http://localhost:3000
Notes: Existing portfolio and Alpaca modules now support a paper account refresh path that pulls account and positions through a testable adapter, normalizes stocks plus cash, flags stale or unreconciled state, and stores request metadata only. Existing worker job metadata now represents account sync work without adding a new queue component.
```

```text
Slice: BACKTEST-LAB-SINGLE-STOCK
Branch: codex/backtest-lab-single-stock
Owner: Codex
Status: merged
Files changed: contracts, API schemas/routes, backtest module, Alpaca historical bars adapter, API tests, worker job metadata, worker tests, Backtest Lab UI
Validation: pnpm -r lint; make lint-python; pnpm -r test; make test-python; pnpm build; git diff --check; browser validation on http://localhost:3000
Notes: Existing API and Alpaca modules now support single-stock backtest creation/list/detail with historical bars request metadata, input hashes, summary metrics, decision counts, time in cash, and no raw OHLCV persistence. Existing worker job metadata now represents backtest work.
```

```text
Slice: ORDER-PREVIEW-RISK-GATES
Branch: codex/order-preview-risk-gates
Owner: Codex
Status: merged
Files changed: contracts, API schemas/routes, order preview module, API tests, worker job metadata, worker tests, Paper Deployment UI, CSS
Validation: pnpm -r lint; make lint-python; pnpm -r test; make test-python; pnpm build; git diff --check; browser validation on http://localhost:3000
Notes: Existing strategy decision flow now produces deterministic paper order previews with decision, confidence, portfolio, account, cash, and asset gates. Preview includes projected allocation/cash impact and rejection reasons, and explicitly does not submit orders.
```

```text
Slice: STRATEGY-COMPARISON
Branch: codex/strategy-comparison
Owner: Codex
Status: merged
Files changed: contracts, API schemas/routes, comparison module, backtest summaries, API tests, Strategy Comparison UI, CSS
Validation: pnpm -r lint; make lint-python; pnpm -r test; make test-python; pnpm build; git diff --check; browser validation on http://localhost:3000
Notes: Existing backtest summaries now carry strategy identity, and the comparison endpoint derives rankings from backtest metrics plus confidence evidence. The existing leaderboard screen now supports sort/status/min-confidence controls and shows comparison lineage without adding new architecture components.
```

```text
Slice: AUDIT-EVENTS-FOUNDATION
Branch: codex/audit-events-foundation
Owner: Codex
Status: merged
Files changed: contracts, API schemas/routes, audit event helper module, API tests, Audit & Health UI, CSS
Validation: pnpm -r lint; make lint-python; pnpm -r test; make test-python; pnpm build; git diff --check; browser validation on http://localhost:3000
Notes: Adds deterministic account-scoped audit event records for strategy creation, validation, decisions, backtests, confidence changes, order previews, paper submissions, and Alpaca request metadata. Audit events include actor, object, outcome, reason codes, idempotency key, and request metadata with raw provider payloads omitted.
```

```text
Slice: PAPER-ORDER-SUBMIT-RECONCILE
Branch: claude/paper-order-submit-reconcile-impl
Owner: Claude
Status: merged
Files changed: contracts, API schemas/routes, paper orders module, Alpaca paper orders gateway, API tests, worker job metadata, worker tests, Paper Deployment UI, CSS, design spec
Validation: pnpm -r lint; make lint-python; pnpm -r test; make test-python; pnpm build; git diff --check; API smoke checks against /accounts/:id/strategies/:sid/paper-orders, /paper-orders, /paper-orders/:pid/reconcile; browser validation on http://localhost:8766
Notes: Server re-builds the preview on submit and verifies preview_id and approved status before any gateway call. Deterministic client_order_id (co-{preview_id}) makes resubmits idempotent at both store and gateway. Reconcile endpoint pulls fresh status/fill via fetch_order and appends provider request metadata. Static gateway rejects non-paper mode at the boundary. Paper Orders UI section renders client_order_id, status chip, fill summary, and approver evidence.
```

```text
Slice: REC-MARKET-DATA-FOUNDATION (STAKES-54)
Branch: STAKES-54-rec-market-data-foundation-m3x8
Owner: Cursor agent
Status: in_review
Files changed: packages/market-signals (new shared indicator package and tests), worker market calendar, Alpaca batch bars and calendar gateway, universes, data_ingestion handler and scheduler, job payload validation, consumer and main wiring, runtime-config feed setting, worker settings, market_daily_features migration, persistence schema test, contracts data_ingestion schema and test, Makefile, Dockerfiles, CI path filters, docs/secrets.md, design doc
Validation: make lint-python; make test-python; pnpm -r lint; pnpm -r test; pnpm build; git diff --check; alembic upgrade head, downgrade -1, upgrade head against a disposable Postgres 17 container; end-to-end ingestion into that database twice confirmed idempotent upsert
Notes: data_ingestion accepts exactly one of symbol, symbols, or universe_id plus optional session_date; explicit dates must be completed sessions (close plus delay). Rows store feed, adjustment, a request fingerprint, Alpaca X-Request-ID values, an input hash, and references to immutable market_input_snapshots so values recompute exactly even after Alpaca revises adjusted history. Relative strength uses SPY closes on the same two session dates and is null otherwise. The scheduler catches up recent sessions without rows and publishes each job and its marker in one Redis Lua script. Worker Compose passes market-data credentials and settings. Insufficient history yields null long-window fields. Symbols missing the target session bar are skipped with a reason code; gaps produce data_status incomplete. Shared jobs run under STAKES_MARKET_DATA_PLATFORM_ACCOUNT_ID; scheduling is off when unset. Provider calendar is cached for one hour and falls back to static NYSE rules with early closes. Provider request metadata now uses the real clock; static fixtures keep the fixed timestamp.
```

```text
Slice: REC-HOLDINGS-REPOSITIONING (STAKES-58)
Branch: STAKES-58-rec-holdings-repositioning-2de9
Owner: Cursor agent
Status: in_review
Files changed: packages/portfolio-rules (new shared package for tolerance bands, holding states, trailing stops, FIFO lots, and the tax gate, with tests), worker paper cycle band logic, holdings_review worker handler and Postgres repository, job/consumer/main wiring, reposition_proposals and holding_trailing_stops migration, API reposition proposal service and routes, decision signals, order preview call site, schemas, contracts, Makefile, Dockerfiles, CI path filters
Validation: make lint-python; make test-python; pnpm lint; pnpm test; pnpm build; alembic upgrade head, downgrade -1, upgrade head against a disposable Postgres 17 container; a holdings review run twice against that database confirmed proposal upsert, the never-lowered stop trigger, the audit row, and the API store reads
Notes: evaluate_paper_cycle and the coordinated cycle trade only when a weight leaves its band (max of 5 points, 25% of target, or the policy drift threshold) and size to the band edge, funding buys with cash before sale proceeds. Holdings review assigns EXIT > TRIM > RAISE_STOP > ADD > HOLD per held symbol from market_daily_features; EXIT and TRIM carry a FIFO tax gate built from the FILL activity history that portfolio sync already stores, and any history gap makes the gate conditional. Trade plans (STAKES-56) and regime (STAKES-57) are not on this base, so the SMA 50 exit fallback applies and ADD reports missing inputs. Decision signals are required arguments; non-demo signals come from stored feature rows and fail closed with MARKET_SIGNAL_* reason codes. No job or route submits or stages an order; a paper preview from a proposal is an explicit POST. Daily scheduling is left to STAKES-61. Review round 1: unopened positions open to the full target; the stop entry is the last zero-to-positive transition and the highest close comes from stored feature rows since entry; stale feature rows and stale proposals are rejected; targets come from strategies deployed to the reviewed account; previews keep the proposal open with last_preview_id; Postgres paths run in infra/scripts/run-integration-tests.sh.
```

```text
Slice: REC-TRADE-CALL-LIVE-ENGINE (STAKES-55)
Branch: STAKES-55-rec-trade-call-live-engine-9dfa
Owner: Cursor agent
Status: in_review
Files changed: packages/market-signals trade_call engine and tests, API trade_calls and new market_features reader, trade-call request/source schemas, worker trade_calls handler and tests, consumer/main/jobs wiring, contracts trade-call and job payload schemas and test, route inventory test and integration script PYTHONPATH
Validation: make lint-python; make test-python; pnpm lint; pnpm test; pnpm build; smoke against a disposable Postgres 17 container: migrations, ingestion of synthetic provider-labeled bars, API create/list/detail with STAKES_DEMO_MODE=false, worker handler persistence of decision_runs, audit_events, and the trade_call.ready notification
Notes: API sync mode and the worker queued mode both call stakes_market_signals.trade_call.compute_trade_call on stored market_daily_features rows, so payloads are identical for identical inputs (checked by a test that runs the worker handler in a subprocess). The verifier checks feature session against the latest completed session and quote age against the account tolerance, recomputes every feature from the stored market_input_snapshots and compares values and input_hash, and requires provider, feed, timestamp, and provider request IDs for every numeric field. Liquidity uses 20-session average dollar volume with feed defaults (sip 20M, iex 500k, static 0); minimum_liquidity is deprecated and converted at the latest close. IEX caps confidence at 69 (medium). SELL_CALL requires a held position and carries an invalidation level instead of short targets. The queued payload carries the account inputs (risk policy, position, asset validation) the API resolved. Retryable verifier failures raise RetryableTradeCallVerificationError until the final attempt, which persists DATA_REJECTED. Demo mode uses DemoTradeCallAdapter: fixture rows built in memory, frozen clock, sources labeled DEMO_FIXTURE.
```

```text
Slice: REC-SETUPS-AND-PLANS (STAKES-56)
Branch: STAKES-56-rec-setups-and-plans-f924
Owner: Cursor agent
Status: in_review
Files changed: packages/market-signals setups module (setup detection, extension and gap rules, structural targets, reward/risk, sizing, event check, plan lifecycle rules, SetupParameters), synthetic setup fixtures, trade_call engine delegation, account sizing inputs and tests; API trade_plans module and repository, trade_calls plan persistence, preview conversion, sizing inputs and demo fixture, trade-call and trade-plan schemas, audit actions, trade_plans migration and tests; worker trade_calls plan persistence and payload field, jobs payload field, tests; contracts trade-call plan fields, job payload sizing and avoid_earnings_window, audit enums and test
Validation: make lint-python; make test-python; pnpm lint; pnpm test; pnpm build; alembic upgrade head, downgrade -1, upgrade head against a disposable Postgres 17 container; API and worker plan writes against that database, including idempotent retries and the append-only trigger
Notes: BUY_CALL requires a named setup (breakout_base, pullback_trend, reclaim) evaluated from the stored feature row and its bar snapshot. Extended closes are NO_TRADE with EXTENDED_FROM_SMA20. Targets are structural (swing high, 52-week high set by an earlier session, measured move); without them targets are labeled R_MULTIPLE and reward/risk is omitted. Reward/risk uses the top of the entry zone. The size hint applies max_single_position_pct, the cash buffer, and the evaluate_strategy_limits remaining budget, then a regime multiplier of 1.0 with regime not_configured. No earnings source exists, so event_check is NOT_CONFIGURED, earnings_calendar is a missing input, and confidence is capped at lower (confidence_cap carries the reason codes). Plans persist in trade_plans with a creation row in append-only trade_plan_events and audit events; a successful paper preview converts the plan. The gap and session rules are pure functions; scheduling them is STAKES-61. SELL_CALL keeps the STAKES-55 exit levels and creates no plan.
```

```text
Slice: REC-ROLE-RECORDS-AND-LABELS (STAKES-59)
Branch: STAKES-59-rec-role-records-and-labels-caea
Owner: Cursor agent
Status: in_review
Files changed: packages/market-signals role_records module (role records, confidence and risk labels, thesis text) and tests, setups confidence-cap removal and tests, shared universes module, trade_call engine delegation and cohort SQL, API market_features cohort reader, API trade_calls cohort wiring, trade-call role record/label/ranking schemas, worker trade_calls cohort reader and wiring, worker universes re-export, contracts trade-call schemas and test, web trade-call panel, trade-call presentation helper, and API client test
Validation: make lint-python; make test-python; pnpm lint; pnpm test; pnpm build; browser check of the Trade Call Dashboard on the worktree ports with demo trade calls
Notes: agent_outputs now holds role records (planner, market_data, technical, risk, synthesis, verifier, explanation, plus tax on SELL_CALL) built from what the engine ran: status, confidence, data_as_of per source, proposed actions with stable IDs, missing inputs, open questions, and reason codes. A blocked role forces NO_TRADE or DATA_REJECTED and its reason codes join blocked_reason_codes. confidence_score and score_breakdown stay in the response as deprecated nulls; confidence_label, risk_label, and ranking_columns are new. The risk label is the highest tercile of ATR percent, distance to the swing-low invalidation, and inverse dollar volume against fresh shared rows of the platform default universe for the same session and feed; fewer than 10 cohort rows gives a null label with risk_cohort_insufficient. Stacked on STAKES-56: the technical and final calls both come from setups.propose_call, the event check and setup type are read as STAKES-56 emits them, and the confidence cap (EVENT_CHECK_NOT_CONFIGURED, TARGETS_R_MULTIPLE_ONLY) is decided by the confidence label, so confidence_cap carries reason codes and a null max_score. The IEX cap keys on the feature row feed and the quote feed; LIQUIDITY_DATA_UNAVAILABLE lowers confidence; the verifier summary lists only checks that ran; thesis text follows the setup type. The earnings NOT_CONFIGURED cap applies to entries (BUY_CALL) only; other calls report the missing earnings calendar without being capped. Distance to invalidation uses the plan invalidation when a plan exists and the swing low otherwise, with the basis recorded. The cohort is pinned to the subject's provider, feed, and adjustment and recorded as sorted symbol and input_hash pairs in input_references.risk_cohort, with a sha256 fingerprint in ranking_columns. Market regime is not computed yet, so synthesis lists market_regime as missing and no call reaches higher confidence until STAKES-57. Stored payloads with the old agent output shape are upgraded on read and tagged LEGACY_AGENT_OUTPUT. No migration.
```

```text
Slice: REC-REGIME-AND-DAILY-SCAN (STAKES-57)
Branch: STAKES-57-rec-regime-and-daily-scan-d0b7
Owner: Cursor agent
Status: in_review
Files changed: packages/market-signals regime module (realized volatility, volatility percentile, breadth, classification, effects, snapshot hashing), scan identity/bounds module, shared trade_call_enqueue (request defaults, default risk policy, account inputs, job envelope) and strategy_limits modules used by API risk, operations, and trade_calls, regime_snapshot_fixture in setup_fixtures, role_records synthesis regime gaps, setups and trade_call regime input with tests; worker market_scan module (filters, exclusions, ranking, account universe, account inputs, fan-out, scheduler, Postgres stores), data_ingestion regime computation and post-ingestion hook, jobs/consumer/main wiring, trade_calls scan_run_id allow-list, plan linking, and regime reader, tests; API scans module and routes, regime reader, sync trade-call regime input, scan schemas, audit actions, route inventory and schema tests; migration 202611130001 (market_regime_snapshots, scan_runs); contracts market_scan job, scan_run_id, scan schemas, audit enums and test; integration tests for the scheduled scan and the scan store
Validation: make lint-python; make test-python; pnpm lint; pnpm test; pnpm build; alembic upgrade head, downgrade -1, upgrade head on postgres:16-alpine; infra/scripts/run-integration-tests.sh on the slice ports; live API smoke of POST/GET list/GET detail scan routes
Notes: The regime is computed at the end of a universe data_ingestion run from SPY bars ending at the session and the session's rows (breadth excludes and counts null SMA 50 rows); missing inputs never satisfy a condition, so incomplete history cannot classify risk_on. A missing SPY session bar writes no snapshot, and the session then reads as not_configured. Scans are enqueued only for the latest completed session, one per account with account_settings.settings.recommendations_enabled = true, request key <account>:market-scan:<session>. The scan universe is platform_default plus recommendation_watchlist plus symbols in the latest portfolio snapshot. Filters run in order and each exclusion records its first failed filter; overrides may only tighten filters. Liquidity uses the STAKES-55 feed defaults (SIP 20,000,000; IEX 500,000 labeled provisional and IEX-derived). The relative-strength percentile ranks fresh universe rows for the session. Completed scan runs are immutable and keyed by a deterministic scan run ID, so reruns return the stored run and re-attempt fan-out; each finalist publishes at most once (atomic marker) with request key <account>:<scan_run_id>:<symbol>, and the existing verified trade-call handler writes the decision run, plan (linked by scan_run_id), and audit events. Finalists go through the same request defaults, default risk policy, strategy limits, account inputs, and job envelope as API trade calls (stakes_market_signals.trade_call_enqueue); an account without a risk_policy_versions row uses the default policy and the fan-out entry records RISK_POLICY_DEFAULT. Platform-account display limits live in Supabase, so the worker default uses the platform fallbacks. Asset validation uses the configured supported symbols or the Alpaca paper assets endpoint; a missing asset validation skips that finalist with a reason code. A missing regime snapshot fails closed: neutral effects (minimum reward/risk +0.5, size x0.75), market_regime in missing_inputs, never risk_on; a partial snapshot reports market_regime.<input> gaps. A manual scan for the latest session before its regime exists is refused with 409 MARKET_DATA_NOT_READY, and the worker retries instead of storing an empty completed run.
```

```text
Slice: REC-OUTCOME-CALIBRATION (STAKES-60)
Branch: STAKES-60-rec-outcome-calibration-8514
Owner: Cursor agent
Status: in_review
Files changed: packages/market-signals outcomes module and tests; worker plan_outcomes handler and tests; API plan_outcomes routes and schemas; contracts setup calibration schemas; plan_outcomes migration; design doc
Validation: make lint-python; make test-python; pnpm lint; pnpm test; pnpm build; integration on worktree ports
Notes: The plan_outcomes job scores every plan without an outcome row (no age lookback). Each run returns per-plan skip reasons plus plans_skipped_by_reason counts; GET setup-calibration exposes those counts from the latest succeeded worker job. Price-basis checks compare the stored trigger close to the trigger bar from the same snapshot series and skip with PRICE_BASIS_MISSING, TRIGGER_BAR_MISSING, or PRICE_ADJUSTMENT_CHANGED when appropriate. Live and backtest calibration stay separate; numeric hit rates display only when entered_n is at least 50. backtestPrior is AVAILABLE only when a backtest row meets that gate; otherwise the API reports BACKTEST_EXECUTOR_NOT_CONFIGURED (no backtest rows) or BACKTEST_SAMPLE_BELOW_MINIMUM. No production LEAN executor is wired, so backtest priors remain empty until one is added. Daily scheduling is STAKES-61.
```

```text
Slice: REC-AI-EXPLANATION-DILIGENCE (STAKES-62)
Branch: STAKES-62-rec-ai-explanation-diligence-dd38
Owner: Cursor agent
Status: in_review
Files changed: packages/market-signals explanation module (output schema, number, source, call, and confidence checks, template fallback, diligence gate) and tests; role_records explanation record builder and advisory-role exemption; worker ai_provider (interface, fake, OpenAI adapter), ai_generation handler, artifact stores, and explanation enqueuer; vendored prompt assets and loader in apps/worker/app/prompts; worker trade_calls explanation hook, consumer and main wiring, worker settings; API ai_explanations enqueue and trade_calls sync hook, API settings; runtime-config AI settings; ai_artifacts migration and schema test; worker Compose environment and rendered production Compose test; docs/secrets.md
Validation: make lint-python; make test-python; alembic upgrade head, downgrade -1, upgrade head against a disposable postgres:16-alpine container; infra/scripts/run-integration-tests.sh on the worktree ports
Notes: AI is off by default (STAKES_AI_EXPLANATIONS_ENABLED=false). When enabled, the worker (queued) and the API (sync) publish one ai_generation job after the trade call is persisted, request key <platform_account_id>:explain:<run_id>; publishing is best effort and never delays the call. The handler sends only the verified payload to the provider: no run, account, or plan identifiers, no provider request IDs or source URLs, and a size_hint reduced to the method, entry and invalidation prices, risk per share and risk percent per share, the policy risk-per-trade percent, each cap's name, status, limit percent, and whether it applied, the applied cap names, the regime and its size multiplier, and reason codes. Account equity, risk budget, position value, share counts (shares, risk_based_shares, caps[].max_shares), and position_pct_of_equity are not sent, because equity and the risk budget can be recomputed from them. The system prompt is built from stock-scanner-analyst and trade-plan-method vendored at skills main 4ecdcaaa7090b2ca8c8746a33e81ef9bd9e89461. Output is JSON {thesis, contrary_thesis, risks} of {text, sources} statements; it is rejected when it fails the schema, writes a number, date, or time absent from the payload at 2-decimal precision (a negative number must match a negative payload value), ties a number to entry, stop, invalidation, a target, reward/risk, or shares when it is not that field's payload value (AI_OUTPUT_NUMBER_MISATTRIBUTED), cites or names a source the payload does not carry, restates a different call or confidence label, or uses guarantee, order, or shorting language. Accepted text replaces trade_thesis and contrary_thesis (risks prefixed "Risk: "). The engine caveat lines (confidence cap, Blocked by, IEX feed notes, the SELL_CALL long-only line, and the demo label) open the contrary thesis in engine order and the AI text follows; an AI line worded as one of those caveats is dropped and recorded as AI_OUTPUT_CAVEAT_LINE_DROPPED. Rejected output keeps the template and marks the explanation role blocked with AI_OUTPUT_REJECTED, which never changes the call because explanation is an advisory role. Disabled mode or a missing OPENAI_API_KEY makes no provider call and reports AI_EXPLANATION_NOT_CONFIGURED. With AI enabled, an explainable call is persisted with AI_EXPLANATION_PENDING; if publishing the job fails, the stored call is switched to AI_EXPLANATION_FAILED with AI_EXPLANATION_ENQUEUE_FAILED unless a job result already replaced the pending record. Provider timeouts retry through WORKER_MAX_ATTEMPTS, then keep the template with AI_PROVIDER_UNAVAILABLE. Every terminal outcome is an ai_artifacts row (prompt hash, prompt source SHA, model, input hash, output, output hash, validation result, rejection reason, timing, decision_runs id). No filings source exists, so diligence is DILIGENCE_NOT_CONFIGURED; the gate and the lower-only merge are tested. Migration 202611150001.
```

```text
Slice: REC-DAILY-WORKFLOW-UI backend (STAKES-68, part of STAKES-61)
Branch: STAKES-61-rec-daily-workflow-ui-62a1
Owner: Cursor agent
Status: in_review
Files changed: packages/market-signals setups pre_open_transition and the PRE_OPEN_* reason codes, tests; worker plan_outcomes event_session for pre-open events; worker pre_open_check (handler, Postgres and memory repositories, PreOpenCheckScheduler, job builder), plan_notifications (strategy-alert broadcasts and fan-out publisher), post_ingestion_scheduler (holdings_review and plan_outcomes after the market scan), holdings_review EXIT/TRIM notification hook, jobs/consumer/main wiring, tests including Postgres integration and column-width tests; contracts pre_open_check job and test; infra/scripts/run-integration-tests.sh; design doc
Validation: make lint-python; make test-python; pnpm lint; pnpm test; pnpm build; infra/scripts/run-integration-tests.sh on the worktree ports
Notes: PreOpenCheckScheduler runs in the worker main loop beside the ingestion scheduler, under STAKES_MARKET_DATA_PLATFORM_ACCOUNT_ID, and publishes one pre_open_check job (request key pre-open:<session>) between 09:00 ET and the session open on calendar session days, with the atomic publish-once script and queue backpressure; a missed window is not caught up because the check reads pre-market quotes. The handler evaluates every WAITING and ARMED plan with pre_open_transition (gap, invalidation, expiry, zone, in the order of evaluate_plan_session): the latest quote mid stands in for the open, the gap rule uses the previous session's fresh ATR 14 and is reported as gap_check_atr in missing_inputs when absent, stale or invalid quotes skip price rules, and expiry needs no quote. After the open only expiry is applied. Each transition updates the plan only if its state is unchanged and writes the trade_plan_events row, a trade_plan.state_changed audit event, and, for ARMED, GAPPED_ABANDON, and INVALIDATED, a notification_broadcasts row on system.strategy_alerts in one transaction, so reruns write nothing. Fan-out jobs are published after commit, and broadcasts still queued for the run's correlation ID are republished on the next run. Holdings review notifies once per open EXIT or TRIM proposal of the latest session (idempotency key reposition:<proposal_id>:<state>). The existing notification_fanout handler applies check_eligibility per recipient, so list preferences, unsubscribe-all, suppressions, and consent are honoured; no fan-out change was needed. After ingestion the hook publishes the market scans, one holdings_review per active connected account of each recommendations-enabled account (request key from build_holdings_review_job), and one plan_outcomes run per account with plans lacking an outcome (<account>:plan-outcomes:<session>). Generated IDs are hashed and tested at column maximums read from the migrations. No migration.
```
