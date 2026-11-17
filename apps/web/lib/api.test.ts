import assert from "node:assert/strict";
import test from "node:test";

import { ApiRequestError, stakesApi } from "./api.ts";
import { API_CONTRACT_VERSION } from "@stakes/contracts";

const validMe = {
  user_id: "user-1",
  email: "user@example.com",
  profile_type: "admin",
  active_platform_account_id: null,
  accessible_platform_account_ids: ["account-1"],
};

test("backtest equity curve accepts signed drawdown from the API", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(
      JSON.stringify([
        {
          backtest_id: "bt-1",
          platform_account_id: "account-1",
          timestamp: "2025-01-02T21:00:00Z",
          equity: 99000,
          stock_market_value: 9000,
          cash_balance: 90000,
          stock_allocation_pct: 9.09,
          cash_allocation_pct: 90.91,
          drawdown_pct: -1,
        },
      ]),
      {
        status: 200,
        headers: { "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION) },
      },
    );
  try {
    const points = await stakesApi.backtestEquityCurve(
      "account-1",
      "bt-1",
      "test-token",
    );
    assert.equal(points[0].drawdownPct, -1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("backtest submission sends the scoped configuration and reports validation errors", async () => {
  const originalFetch = globalThis.fetch;
  let captured: { input: RequestInfo | URL; init?: RequestInit } | undefined;
  globalThis.fetch = async (input, init) => {
    captured = { input, init };
    return new Response(
      JSON.stringify({ detail: "BACKTEST_DATE_RANGE_INVALID" }),
      {
        status: 422,
        headers: { "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION) },
      },
    );
  };
  try {
    await assert.rejects(
      stakesApi.createBacktest(
        "account-1",
        {
          strategyVersionId: "strategy-1-v1",
          symbol: "AAPL",
          startDate: "2025-01-01",
          endDate: "2025-12-31",
          initialCapital: 100000,
          benchmarkSymbol: "SPY",
          timeframe: "1Day",
          adjustment: "split",
          feesPct: 0.1,
          slippagePct: 0.2,
        },
        "test-token",
      ),
      /BACKTEST_DATE_RANGE_INVALID/,
    );
    assert.ok(captured);
    assert.ok(String(captured.input).endsWith("/accounts/account-1/backtests"));
    assert.equal(captured.init?.method, "POST");
    assert.equal(
      new Headers(captured.init?.headers).get("authorization"),
      "Bearer test-token",
    );
    assert.deepEqual(JSON.parse(String(captured.init?.body)), {
      strategy_version_id: "strategy-1-v1",
      symbol: "AAPL",
      start_date: "2025-01-01",
      end_date: "2025-12-31",
      initial_capital: 100000,
      benchmark_symbol: "SPY",
      timeframe: "1Day",
      adjustment: "split",
      fees_pct: 0.1,
      slippage_pct: 0.2,
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("confidence history uses the scoped endpoint and accepts score-free evidence", async () => {
  const originalFetch = globalThis.fetch;
  let requestedUrl = "";
  globalThis.fetch = async (input) => {
    requestedUrl = String(input);
    return new Response(
      JSON.stringify([
        {
          confidence_id: "assessment-1",
          platform_account_id: "account-1",
          strategy_id: "strategy-1",
          strategy_version_id: "strategy-1-v1",
          score: null,
          label: null,
          status: "backtested",
          source: "BACKTEST",
          policy_version: "backtest-evidence-v1",
          reason_codes: ["BACKTEST_COMPLETED"],
          limitations: ["Backtest results are hypothetical"],
          missing_inputs: ["CALIBRATED_SCORE"],
          evidence: [
            {
              evidence_id: "ev-1",
              evidence_type: "backtest",
              label: "Backtest",
              reference_id: "bt-1",
              created_at: "2026-11-16T12:00:00Z",
            },
          ],
          sample_size: 250,
          data_feed: "iex",
          data_adjustment: "all",
          data_start_date: "2025-01-01",
          data_end_date: "2025-12-31",
          data_snapshot_hash: "a".repeat(64),
          fees_pct: 0.1,
          slippage_pct: 0.2,
          missing_data_flags: [],
          assessed_at: "2026-11-16T12:01:00Z",
        },
      ]),
      {
        status: 200,
        headers: {
          "Content-Type": "application/json",
          "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
        },
      },
    );
  };

  try {
    const history = await stakesApi.strategyConfidenceHistory(
      "account-1",
      "strategy-1",
      "token",
    );
    assert.ok(
      requestedUrl.endsWith(
        "/accounts/account-1/strategies/strategy-1/confidence-history",
      ),
    );
    assert.equal(history[0].score, null);
    assert.equal(history[0].sampleSize, 250);
    assert.equal(history[0].evidence[0].referenceId, "bt-1");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

const validPlatformAccount = {
  id: "account-1",
  name: "Paper account",
  status: "active",
  default_currency: "USD",
  created_at: "2026-08-26T00:00:00Z",
  allowed_asset_classes: ["equity"],
  feature_flags: [],
  risk_limits: {},
  member_count: 1,
  kill_switch: "inactive",
};

const serializedDeploymentResponse = {
  id: "deployment-1",
  platform_account_id: "account-1",
  strategy_version_id: "strategy-1",
  strategy_policy_version: 1,
  strategy_drawdown_pct: 10,
  strategy_name: "Fixture strategy",
  strategy_version: "v1",
  connected_account_name: "Paper account",
  connected_financial_account_id: "connected-account-1",
  allocation: "$50,000",
  environment: "paper",
  mode: "supervised",
  schedule: "manual",
  status: "ready",
  caps: {
    max_notional_per_order: 20_000,
    max_daily_notional: 20_000,
    max_daily_orders: 1,
  },
  approved_by_user_id: null,
  drift: "n/a",
  last_run: "2026-08-26T00:00:00Z",
  next_run: "manual",
  preview_status: "rejected",
  preview_side: "none",
  estimated_cash_impact: "$0",
  projected_cash_allocation: "0.0%",
  gate_summary: "5 passed, 1 blocked",
  rejection_reasons: [],
  paper_orders: [],
};

test("api responses are transformed and validated at the boundary", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify(validMe), {
      status: 200,
      headers: {
        "Content-Type": "application/json",
        "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
      },
    });

  try {
    assert.deepEqual(await stakesApi.me(), {
      userId: "user-1",
      email: "user@example.com",
      profileType: "admin",
      activePlatformAccountId: null,
      accessiblePlatformAccountIds: ["account-1"],
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("API requests use the versioned snake-case boundary", async () => {
  const originalFetch = globalThis.fetch;
  let captured: { input: RequestInfo | URL; init?: RequestInit } | undefined;
  globalThis.fetch = async (input, init) => {
    captured = { input, init };
    return new Response(
      JSON.stringify({
        platform_account_id: "account-1",
        symbols: ["AAPL"],
        fallback_symbols: ["MSFT"],
      }),
      {
        status: 200,
        headers: {
          "Content-Type": "application/json",
          "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
        },
      },
    );
  };

  try {
    assert.deepEqual(
      await stakesApi.updateSupportedStrategySymbols(
        "account-1",
        { symbols: ["AAPL"] },
        "test-token",
      ),
      {
        platformAccountId: "account-1",
        symbols: ["AAPL"],
        fallbackSymbols: ["MSFT"],
      },
    );
    assert.ok(captured);
    assert.equal(
      String(captured.input),
      "http://127.0.0.1:8000/accounts/account-1/supported-strategy-symbols",
    );
    assert.equal(captured.init?.method, "PATCH");
    const headers = new Headers(captured.init?.headers);
    assert.equal(headers.get("authorization"), "Bearer test-token");
    assert.equal(
      headers.get("x-stakes-contract-version"),
      String(API_CONTRACT_VERSION),
    );
    assert.equal(captured.init?.body, JSON.stringify({ symbols: ["AAPL"] }));
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api responses reject a missing contract version", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify(validMe), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });

  try {
    await assert.rejects(stakesApi.me(), (error: unknown) => {
      assert.ok(error instanceof ApiRequestError);
      assert.equal(error.code, "API_CONTRACT_VERSION_UNSUPPORTED");
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api responses reject a mismatched contract version", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify(validMe), {
      status: 200,
      headers: {
        "Content-Type": "application/json",
        "X-Stakes-Contract-Version": "999",
      },
    });

  try {
    await assert.rejects(stakesApi.me(), (error: unknown) => {
      assert.ok(error instanceof ApiRequestError);
      assert.equal(error.code, "API_CONTRACT_VERSION_UNSUPPORTED");
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("invalid api responses fail closed with a contract error", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({ ...validMe, unexpected_field: "not-in-contract" }),
      {
        status: 200,
        headers: {
          "Content-Type": "application/json",
          "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
        },
      },
    );

  try {
    await assert.rejects(stakesApi.me(), (error: unknown) => {
      assert.ok(error instanceof ApiRequestError);
      assert.equal(error.code, "API_CONTRACT_INVALID");
      assert.equal(error.category, "contract");
      assert.equal(error.retryable, false);
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("typed account responses reject unknown fields", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({ ...validPlatformAccount, unexpected_field: true }),
      {
        status: 200,
        headers: {
          "Content-Type": "application/json",
          "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
        },
      },
    );

  try {
    await assert.rejects(
      stakesApi.platformAccount("account-1"),
      (error: unknown) => {
        assert.ok(error instanceof ApiRequestError);
        assert.equal(error.code, "API_CONTRACT_INVALID");
        return true;
      },
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("serialized API deployment responses cross the web contract boundary", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify([serializedDeploymentResponse]), {
      status: 200,
      headers: {
        "Content-Type": "application/json",
        "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
      },
    });

  try {
    const [deployment] = await stakesApi.deployments("account-1");
    assert.equal(deployment.strategyDrawdownPct, 10);
    assert.equal(deployment.caps.maxDailyOrders, 1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("contract version is checked before error and no-content handling", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({
        error: {
          code: "INTERNAL_SERVER_ERROR",
          category: "internal",
          message: "The server could not complete the request.",
          retryable: true,
          details: {},
        },
      }),
      {
        status: 500,
        headers: {
          "Content-Type": "application/json",
          "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
        },
      },
    );

  try {
    await assert.rejects(stakesApi.me(), (error: unknown) => {
      assert.ok(error instanceof ApiRequestError);
      assert.equal(error.code, "INTERNAL_SERVER_ERROR");
      assert.equal(error.category, "internal");
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("version-compatible 204 responses return no content", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(null, {
      status: 204,
      headers: {
        "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
      },
    });

  try {
    assert.equal(
      await stakesApi.removePredictionMarketWatchlistItem(
        "account-1",
        "item-1",
      ),
      undefined,
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

const serializedTradeCall = {
  run_id: "tc-account-1-nvda-20261110",
  platform_account_id: "account-1",
  ticker: "NVDA",
  timeframe: "swing",
  status: "completed",
  final_call: "NO_TRADE",
  direction: null,
  current_price: 151.8,
  entry_zone: null,
  targets: [],
  stop_loss: null,
  risk_reward: null,
  confidence_score: null,
  score_breakdown: null,
  confidence_label: "medium",
  risk_label: null,
  ranking_columns: {
    setup_type: null,
    relative_strength_percentile: null,
    reward_risk_t1: null,
    atr_pct: 1.42,
    dollar_volume: 25_000_000,
    distance_to_invalidation_pct: 3.1,
    distance_to_invalidation_basis: "swing_low",
    event_flag: null,
    cohort_size: 4,
    cohort_fingerprint: null,
  },
  verification: {
    status: "PASS",
    passes_completed: 2,
    failed_items: [],
    blocked_reason_codes: ["TECHNICAL_SETUP_NOT_ACTIONABLE"],
    data_freshness: "PASS",
    source_traceability: "PASS",
    calculation_reproducibility: "PASS",
    risk_rules: "PASS",
  },
  sources: [],
  trade_thesis: [],
  contrary_thesis: [],
  prompt_actions: [
    {
      action: "create_paper_preview",
      label: "Create paper preview",
      enabled: false,
      reason_codes: ["VERIFIED_ACTIONABLE_CALL_REQUIRED"],
    },
  ],
  agent_outputs: [
    {
      role: "risk",
      status: "conditional",
      confidence: "medium",
      data_as_of: { market_daily_features_iex: "2026-11-09T21:35:00Z" },
      proposed_actions: [
        {
          id: "risk-1",
          action: "no-action",
          account: null,
          security: "NVDA",
          amount: null,
          depends_on: ["technical-1"],
        },
      ],
      missing_inputs: ["risk_cohort_insufficient", "earnings_calendar"],
      open_questions: [],
      reason_codes: ["LIQUIDITY_FEED_IEX", "EVENT_CHECK_NOT_RUN"],
      summary:
        "Checked spread and dollar volume; no risk label (4 cohort rows).",
    },
  ],
  as_of: "2026-11-10T14:00:00Z",
  created_at: "2026-11-10T14:00:00Z",
};

test("trade calls carry role records and labels without a numeric score", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify([serializedTradeCall]), {
      status: 200,
      headers: {
        "Content-Type": "application/json",
        "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
      },
    });

  try {
    const [tradeCall] = await stakesApi.tradeCalls("account-1");
    assert.equal(tradeCall.confidenceScore, null);
    assert.equal(tradeCall.confidenceLabel, "medium");
    assert.equal(tradeCall.riskLabel, null);
    assert.equal(tradeCall.rankingColumns?.cohortSize, 4);
    const [risk] = tradeCall.agentOutputs;
    assert.deepEqual(risk.dataAsOf, {
      marketDailyFeaturesIex: "2026-11-09T21:35:00Z",
    });
    assert.deepEqual(risk.missingInputs, [
      "risk_cohort_insufficient",
      "earnings_calendar",
    ]);
    assert.deepEqual(risk.proposedActions[0].dependsOn, ["technical-1"]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("scan candidate keys with numeric suffixes camelize to the contract", async () => {
  const originalFetch = globalThis.fetch;
  const scanRun = {
    scan_run_id: "scan-1",
    platform_account_id: "account-1",
    session_date: "2026-11-10",
    universe_id: "platform_default",
    universe_size: 412,
    universe_sources: { platform_default: 412 },
    feed: "iex",
    regime: "risk_on",
    regime_inputs_hash: "a".repeat(64),
    max_finalists: 10,
    filter_overrides: {},
    filters: { min_avg_dollar_volume_20: 20000000 },
    match_count: 1,
    exclusions: [],
    candidates: [
      {
        rank: 1,
        symbol: "NVDA",
        setup_present: true,
        setup_type: "breakout_base",
        rs_spy_60: 1.18,
        rs_spy_60_percentile: 94,
        reward_risk_to_t1: 2.4,
        atr_pct: 3.1,
        avg_dollar_volume_20: 3.2e10,
        event_flag: "NONE",
        close: 131.2,
        entry_low: 130.5,
        entry_high: 132,
        invalidation_price: 124.8,
        feed: "iex",
        liquidity_basis: "iex_share_scaled",
      },
    ],
    finalists: ["NVDA"],
    fan_out: [],
    status: "completed",
    error_code: null,
    started_at: "2026-11-10T21:45:00Z",
    completed_at: "2026-11-10T21:45:02Z",
    created_at: "2026-11-10T21:45:00Z",
  };
  globalThis.fetch = async () =>
    new Response(JSON.stringify([scanRun]), {
      status: 200,
      headers: {
        "Content-Type": "application/json",
        "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
      },
    });

  try {
    const [run] = await stakesApi.scans("account-1");
    assert.equal(run.candidates[0].rsSpy60, 1.18);
    assert.equal(run.candidates[0].rsSpy60Percentile, 94);
    assert.equal(run.candidates[0].avgDollarVolume20, 3.2e10);
    assert.equal(run.candidates[0].rewardRiskToT1, 2.4);
    assert.deepEqual(Object.keys(run.filters), ["minAvgDollarVolume20"]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
