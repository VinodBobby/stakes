import assert from "node:assert/strict";
import test from "node:test";

import {
  AuditEventSchema,
  AutomationDeploymentSummarySchema,
  ConnectedAccountResponseSchema,
  MeResponseSchema,
  ErrorEnvelopeSchema,
  PaperOrderActionRecordSchema,
  PaperOrderApprovalRequestSchema,
  PaperOrderApprovalSchema,
  PaperOrderFillSchema,
  PaperOrderPreviewSchema,
  PilotEnrollmentSchema,
  RepositionProposalSchema,
  ReleaseGateReadinessResponseSchema,
  CreateTradeCallRequestSchema,
  TradeCallConfidenceCapSchema,
  TradeCallEntryZoneSchema,
  TradeCallEventCheckSchema,
  TradeCallRankingColumnsSchema,
  TradeCallRiskRewardSchema,
  TradeCallRoleRecordSchema,
  TradeCallSizeHintSchema,
  TradeCallSourceSchema,
  TradeCallTriggerSchema,
  VerifiedTradeCallJobPayloadSchema,
  WorkerJobEnvelopeSchema,
  CreateScanRequestSchema,
  MarketScanJobPayloadSchema,
  ScanRunSchema,
} from "./src/index.ts";
import {
  PlanOutcomeRunQueuedSchema,
  SetupCalibrationListSchema,
  SetupCalibrationSchema,
  TradeCallHitRateSchema,
  TradePlanSchema,
  WorkerJobNameSchema,
} from "./src/index.ts";

test("API worker enqueue and web account responses share safe context contracts", () => {
  const envelope = {
    schema_version: 1,
    job_id: "integration-job-1",
    job_name: "account_sync",
    queue_name: "stakes:stream:account_sync",
    platform_account_id: "platform-account-1",
    requested_by_user_id: "user-1",
    trace_id: "trace-1",
    request_key: "account-sync-1",
    payload: {
      connected_financial_account_id: "connected-account-1",
      provider: "ALPACA",
      provider_environment: "paper",
    },
  };
  assert.equal(WorkerJobEnvelopeSchema.safeParse(envelope).success, true);

  const account = ConnectedAccountResponseSchema.safeParse({
    id: "connected-account-1",
    platformAccountId: "platform-account-1",
    provider: "Alpaca",
    nickname: "Paper fixture",
    kind: "paper",
    status: "active",
    equity: 100_000,
    cash: 100_000,
    buyingPower: 100_000,
    freshness: "fresh",
    reconciliationStatus: "reconciled",
    syncStatus: "synced",
    requestMetadata: [],
    providerAccountId: "fixture-account",
    capabilities: ["account_read"],
    lastAttemptedRefreshAt: null,
    lastSuccessfulRefreshAt: "2026-08-28T12:00:00Z",
    syncError: null,
  });
  assert.equal(account.success, true);
});

test("error envelopes preserve stable categories and safe details", () => {
  const result = ErrorEnvelopeSchema.safeParse({
    code: "CONFIGURATION_REQUIRED_MISSING",
    category: "configuration",
    message: "Required runtime configuration is missing.",
    retryable: false,
    details: { missing: ["SUPABASE_URL"] },
  });

  assert.equal(result.success, true);
});

test("error envelopes accept the canonical unexpected-error category", () => {
  const result = ErrorEnvelopeSchema.safeParse({
    code: "INTERNAL_SERVER_ERROR",
    category: "internal",
    message: "The server could not complete the request.",
    retryable: true,
    details: {},
  });

  assert.equal(result.success, true);
});

test("error envelopes reject unknown fields", () => {
  const result = ErrorEnvelopeSchema.safeParse({
    code: "VALIDATION_FAILED",
    category: "validation",
    message: "Invalid request.",
    retryable: false,
    details: {},
    unexpected: true,
  });

  assert.equal(result.success, false);
});

test("data ingestion payloads name exactly one symbol selector", () => {
  const envelope = (payload) => ({
    schema_version: 1,
    job_id: "job-market-data",
    job_name: "data_ingestion",
    queue_name: "stakes:data_ingestion",
    platform_account_id: "platform-account-1",
    requested_by_user_id: "system",
    trace_id: "trace-1",
    request_key: "market-data:platform_default:2026-11-10",
    payload,
  });

  for (const payload of [
    { symbol: "AAPL" },
    { symbols: ["AAPL", "MSFT"] },
    {
      universe_id: "platform_default",
      session_date: "2026-11-10",
      timeframe: "1Day",
    },
  ]) {
    assert.equal(
      WorkerJobEnvelopeSchema.safeParse(envelope(payload)).success,
      true,
    );
  }
  for (const payload of [
    {},
    { symbol: "AAPL", universe_id: "platform_default" },
    { universe_id: "platform_default", session_date: "11/10/2026" },
  ]) {
    assert.equal(
      WorkerJobEnvelopeSchema.safeParse(envelope(payload)).success,
      false,
    );
  }
});

test("versioned worker envelopes reject unknown fields", () => {
  const result = WorkerJobEnvelopeSchema.safeParse({
    schema_version: 1,
    job_name: "backtest",
    job_id: "job-1",
    context: {
      platform_account_id: "account-1",
      requested_by_user_id: "user-1",
      trace_id: "trace-1",
    },
    payload: {},
    unexpected: true,
  });

  assert.equal(result.success, false);
});

test("worker envelopes reject empty typed payloads", () => {
  const result = WorkerJobEnvelopeSchema.safeParse({
    schema_version: 1,
    job_name: "paper_execution",
    job_id: "job-1",
    payload: {},
  });

  assert.equal(result.success, false);
});

test("notification jobs keep recipients and content out of Redis", () => {
  const context = {
    platform_account_id: "account-1",
    requested_by_user_id: "user-1",
    trace_id: "trace-1",
  };
  const payloads = [
    ["notification", {
      delivery_id: "delivery-1",
      notification_id: "notification-1",
      channel: "email",
    }],
    ["notification_fanout", { broadcast_id: "broadcast-1" }],
    ["contact_import", { import_id: "import-1" }],
  ];

  for (const [job_name, payload] of payloads) {
    assert.equal(
      WorkerJobEnvelopeSchema.safeParse({
        schema_version: 1,
        job_id: `job-${job_name}`,
        job_name,
        ...context,
        payload,
      }).success,
      true,
    );
  }
  assert.equal(
    WorkerJobEnvelopeSchema.safeParse({
      schema_version: 1,
      job_id: "job-notification",
      job_name: "notification",
      ...context,
      payload: {
        delivery_id: "delivery-1",
        notification_id: "notification-1",
        channel: "email",
        recipient_email: "person@example.com",
      },
    }).success,
    false,
  );
});

test("worker contracts accept the exact producer wire shape", () => {
  const envelope = {
    schema_version: 1,
    attempts: 0,
    id: "job-platform-account-run",
    job_id: "job-platform-account-run",
    job_name: "strategy_validation",
    queue_name: "stakes:strategy_validation",
    platform_account_id: "platform-account-id",
    requested_by_user_id: "user-id",
    trace_id: "trace-id",
    correlation_id: "correlation-id",
    environment: "paper",
    context: {
      platform_account_id: "platform-account-id",
      requested_by_user_id: "user-id",
      trace_id: "trace-id",
      correlation_id: "correlation-id",
      environment: "paper",
    },
    request_key: "platform-account-id:run:verified_trade_call",
    payload: {
      kind: "verified_trade_call",
      run_id: "run-platform-account-id",
      ticker: "NVDA",
      timeframe: "swing",
      strategy_type: "long_only",
      minimum_rr: 2,
      risk_per_trade_pct: 0.5,
      max_spread_pct: 0.5,
      minimum_liquidity: 1_000_000,
      require_human_approval: true,
    },
  };

  assert.equal(WorkerJobEnvelopeSchema.safeParse(envelope).success, true);
  assert.equal(
    VerifiedTradeCallJobPayloadSchema.safeParse(envelope.payload).success,
    true,
  );
  assert.equal(
    VerifiedTradeCallJobPayloadSchema.safeParse({
      ...envelope.payload,
      retryable_verifier_fields: [],
    }).success,
    true,
  );
});

test("worker contracts accept the scheduler paper-execution wire shape", () => {
  const result = WorkerJobEnvelopeSchema.safeParse({
    schema_version: 1,
    attempts: 0,
    job_id: "job-automation-tick",
    job_name: "paper_execution",
    queue_name: "stakes:stream:paper_execution",
    platform_account_id: "platform-account-id",
    requested_by_user_id: "usr-admin",
    trace_id: "auto-dep-1-daily-market-open:2026-05-27",
    correlation_id: "auto-dep-1-daily-market-open:2026-05-27",
    environment: "paper",
    payload: {
      automation_deployment_id: "dep-1",
      strategy_version_id: "strat-aapl-cash-v1",
      automation_cycle_id: "cycle-1",
      environment: "paper",
      mode: "automatic",
      schedule: "daily market open",
      tick_window: "daily-market-open:2026-05-27",
      trigger: "automation_scheduler",
      caps: {
        max_notional_per_order: 25_000,
        max_daily_notional: 50_000,
        max_daily_orders: 2,
      },
      strategy_policy_version: 1,
    },
  });

  assert.equal(result.success, true);
});

test("worker contracts reject conflicting aliases", () => {
  const result = WorkerJobEnvelopeSchema.safeParse({
    schema_version: 1,
    id: "job-1",
    job_id: "job-2",
    job_name: "backtest",
    context: {
      platform_account_id: "account-1",
      requested_by_user_id: "user-1",
      trace_id: "trace-1",
    },
    payload: {},
  });

  assert.equal(result.success, false);
});

test("worker contracts require and cross-check execution identity", () => {
  const valid = {
    schema_version: 1,
    job_id: "job-1",
    job_name: "paper_execution",
    platform_account_id: "account-1",
    requested_by_user_id: "user-1",
    trace_id: "trace-1",
    payload: {
      automation_deployment_id: "deployment-1",
      strategy_version_id: "strategy-1",
      strategy_policy_version: 1,
    },
  };

  assert.equal(WorkerJobEnvelopeSchema.safeParse(valid).success, true);
  assert.equal(
    WorkerJobEnvelopeSchema.safeParse({
      ...valid,
      platform_account_id: undefined,
    }).success,
    false,
  );
  assert.equal(
    WorkerJobEnvelopeSchema.safeParse({
      ...valid,
      context: {
        platform_account_id: "different-account",
        requested_by_user_id: "user-1",
        trace_id: "trace-1",
      },
    }).success,
    false,
  );

  const contextual = {
    ...valid,
    correlation_id: "correlation-1",
    environment: "paper",
    connected_financial_account_id: "connected-1",
    context: {
      platform_account_id: "account-1",
      requested_by_user_id: "user-1",
      trace_id: "trace-1",
      correlation_id: "correlation-1",
      environment: "paper",
      connected_financial_account_id: "connected-1",
    },
  };
  assert.equal(WorkerJobEnvelopeSchema.safeParse(contextual).success, true);
  for (const field of [
    "correlation_id",
    "environment",
    "connected_financial_account_id",
  ]) {
    assert.equal(
      WorkerJobEnvelopeSchema.safeParse({
        ...contextual,
        context: { ...contextual.context, [field]: "different-value" },
      }).success,
      false,
    );
  }
});

test("worker contracts accept the complete ai-generation payload", () => {
  assert.equal(
    WorkerJobEnvelopeSchema.safeParse({
      schema_version: 1,
      job_id: "job-ai-1",
      job_name: "ai_generation",
      platform_account_id: "account-1",
      requested_by_user_id: "user-1",
      trace_id: "trace-ai-1",
      payload: {
        prompt: "Summarize the paper fixture.",
        model: "fixture-model",
        input: { symbol: "AAPL" },
        output: { summary: "Fixture output" },
      },
    }).success,
    true,
  );
});

test("nested high-risk contract objects reject unknown fields", () => {
  assert.equal(
    TradeCallEntryZoneSchema.safeParse({
      low: 100,
      high: 101,
      triggerCondition: "breakout",
      unexpected: true,
    }).success,
    false,
  );
  assert.equal(
    PaperOrderFillSchema.safeParse({
      filledQuantity: 1,
      averageFillPrice: 100,
      filledAt: "2026-08-27T20:00:00Z",
      unexpected: true,
    }).success,
    false,
  );
  assert.equal(
    PaperOrderApprovalSchema.safeParse({
      approvalId: "approval-1",
      approverUserId: "user-1",
      approvedAt: "2026-08-27T20:00:00Z",
      unexpected: true,
    }).success,
    false,
  );
  assert.equal(
    PaperOrderApprovalRequestSchema.safeParse({
      previewId: "preview-1",
      approverUserId: "user-1",
      approvedAt: "not-a-datetime",
    }).success,
    false,
  );
  assert.equal(
    PaperOrderActionRecordSchema.safeParse({
      action: "cancel",
      idempotencyKey: "key-1",
      resultPaperOrderId: "order-1",
      unexpected: true,
    }).success,
    false,
  );
});

test("deployment contracts reject malformed risk values and nested fields", () => {
  const valid = {
    id: "deployment-1",
    platformAccountId: "account-1",
    strategyVersionId: "strategy-1",
    strategyName: "Fixture strategy",
    strategyVersion: "v1",
    connectedAccountName: "Paper account",
    allocation: "$50,000",
    environment: "paper",
    mode: "supervised",
    schedule: "manual",
    status: "ready",
    caps: {
      maxNotionalPerOrder: 20_000,
      maxDailyNotional: 20_000,
      maxDailyOrders: 1,
    },
    drift: "n/a",
    lastRun: "2026-08-26T00:00:00Z",
    nextRun: "manual",
    previewStatus: "rejected",
    previewSide: "none",
    estimatedCashImpact: "$0",
    projectedCashAllocation: "0.0%",
    gateSummary: "5 passed, 1 blocked",
    rejectionReasons: [],
    paperOrders: [],
  };

  assert.equal(AutomationDeploymentSummarySchema.safeParse(valid).success, true);
  assert.equal(
    AutomationDeploymentSummarySchema.safeParse({
      ...valid,
      caps: { ...valid.caps, unexpected: true },
    }).success,
    false,
  );
  assert.equal(
    AutomationDeploymentSummarySchema.safeParse({
      ...valid,
      paperOrders: [{
        clientOrderId: "order-1",
        side: "buy",
        notional: "not-a-decimal",
        status: "accepted",
        filledQuantity: "0",
        averageFillPrice: null,
        approverUserId: "user-1",
        submittedAt: "not-a-datetime",
        reconciledAt: null,
      }],
    }).success,
    false,
  );
});

test("typed worker payloads reject invalid symbols and extra fields", () => {
  const result = VerifiedTradeCallJobPayloadSchema.safeParse({
    kind: "verified_trade_call",
    run_id: "run-1",
    ticker: "BAD!",
    timeframe: "swing",
    strategy_type: "long_only",
    minimum_rr: 2,
    risk_per_trade_pct: 0.5,
    max_spread_pct: 0.5,
    minimum_liquidity: 1_000_000,
    extra: true,
  });

  assert.equal(result.success, false);
});

test("identity response contracts are strict and version-compatible", () => {
  const result = MeResponseSchema.safeParse({
    userId: "user-1",
    email: "user@example.com",
    profileType: "admin",
    activePlatformAccountId: null,
    accessiblePlatformAccountIds: ["account-1"],
  });

  assert.equal(result.success, true);
});

const releaseGateEvidence = {
  platformAccountId: "platform-account-id",
  generatedAt: "2026-08-22T20:00:00.000Z",
  status: "ready",
  scope: {
    environment: "live",
    assetClass: "US equities and ETFs",
    accountIds: ["connected-account-id"],
    accountNames: ["Paper fixture"],
    strategyIds: ["strategy-version-id"],
    strategyNames: ["Fixture strategy"],
    durationDays: 30,
    maxCapitalUsd: 5_000,
    maxStrategyAllocationPct: 10,
    maxStrategyDrawdownPct: 30,
    capitalLimits: [
      {
        connectedFinancialAccountId: "connected-account-id",
        accountName: "Paper fixture",
        equityUsd: 100_000,
        maxStrategyAllocationPct: 10,
        maxCapitalUsd: 5_000,
      },
    ],
  },
  checks: [],
  approval: {
    status: "approved",
    actorUserId: "user-id",
    reason: "Approved fixture evidence.",
    approvedAt: "2026-08-22T20:00:00.000Z",
    auditEventId: "audit-event-id",
    evidenceFingerprint: "a".repeat(64),
  },
  warnings: [],
};

test("release gate evidence accepts the shared readiness envelope", () => {
  assert.equal(
    ReleaseGateReadinessResponseSchema.safeParse(releaseGateEvidence).success,
    true,
  );
});

test("pilot enrollment validates durable account limits and gate evidence", () => {
  const result = PilotEnrollmentSchema.safeParse({
    id: "enrollment-id",
    platformAccountId: "platform-account-id",
    connectedFinancialAccountIds: ["connected-account-id"],
    strategyVersionIds: ["strategy-version-id"],
    startedAt: "2026-08-22T20:00:00.000Z",
    expiresAt: "2026-09-21T20:00:00.000Z",
    capitalLimitUsd: 5_000,
    maxStrategyAllocationPct: 10,
    maxDrawdownPct: 30,
    accountLimits: [
      {
        connectedFinancialAccountId: "connected-account-id",
        maxCapitalUsd: 5_000,
        maxStrategyAllocationPct: 10,
        maxDrawdownPct: 30,
      },
    ],
    releaseGateEvidence,
    approvalFingerprint: "a".repeat(64),
    activatedBy: "user-id",
    status: "active",
    blockerReasonCodes: [],
    idempotencyKey: "activate-1",
    lastTransition: "activated",
    lastTransitionIdempotencyKey: "activate-1",
    createdAt: "2026-08-22T20:00:00.000Z",
    updatedAt: "2026-08-22T20:00:00.000Z",
  });

  assert.equal(result.success, true);
});

test("paper order previews retain structured policy evidence", () => {
  const result = PaperOrderPreviewSchema.safeParse({
    previewId: "preview-1",
    platformAccountId: "platform-account-id",
    strategyId: "strategy-id",
    strategyVersionId: "strategy-version-id",
    decisionId: "decision-id",
    confidenceId: "confidence-id",
    connectedFinancialAccountId: "connected-account-id",
    symbol: "AAPL",
    side: "buy",
    status: "rejected",
    estimatedNotional: 100,
    estimatedCashImpact: 100,
    projectedCashBalance: 900,
    projectedCashAllocationPct: 90,
    projectedAllocation: {
      symbol: "AAPL",
      currentAllocationPct: 0,
      projectedAllocationPct: 1,
      targetAllocationPct: 1,
    },
    gates: [],
    rejectionReasons: ["KILL_SWITCH_ACTIVE"],
    policyVersion: 1,
    policyEvaluatedInputs: { kill_switch: "armed" },
    policyAuditEvidence: [{ check: "kill_switch", status: "blocked" }],
    policyEvidenceFingerprint: "a".repeat(64),
    submitted: false,
    createdAt: "2026-08-22T20:00:00.000Z",
  });

  assert.equal(result.success, true);
});

test("audit contracts accept persisted account-context events", () => {
  const result = AuditEventSchema.safeParse({
    auditEventId: "aud-account-context-row-1",
    platformAccountId: "platform-account-id",
    actorType: "user",
    actorId: "supabase-user-id",
    action: "account.context_switched",
    objectType: "platform_account",
    objectId: "platform-account-id",
    outcome: "succeeded",
    reasonCodes: ["ACTIVE_PLATFORM_ACCOUNT_SELECTED"],
    requestMetadata: null,
    idempotencyKey: "audit:account-context-row-1",
    occurredAt: "2026-08-23T23:00:00.000Z",
  });

  assert.equal(result.success, true);
});

test("holdings review jobs and reposition proposals keep sales behind a tax gate", () => {
  const envelope = WorkerJobEnvelopeSchema.safeParse({
    schema_version: 1,
    job_id: "job-holdings-review-1",
    job_name: "holdings_review",
    queue_name: "stakes:holdings_review",
    platform_account_id: "platform-account-1",
    requested_by_user_id: "user-1",
    trace_id: "trace-1",
    connected_financial_account_id: "cfa-1",
    payload: {
      connected_financial_account_id: "cfa-1",
      session_date: "2026-11-10",
    },
  });
  assert.equal(envelope.success, true);

  const proposal = {
    proposalId: "rp-1",
    platformAccountId: "platform-account-1",
    connectedFinancialAccountId: "cfa-1",
    reviewId: "hr-1",
    sessionDate: "2026-11-10",
    symbol: "AAPL",
    state: "TRIM",
    currentWeight: 20,
    targetWeight: 10,
    bandLow: 5,
    bandHigh: 15,
    proposedAction: {
      id: "holdings_review-1",
      role: "holdings_review",
      security: "AAPL",
      action: "sell",
      side: "sell",
      notional: 5000,
      targetWeightPct: 15,
      basis: "band_edge",
      reasonCodes: [],
      requiresUserPreview: true,
    },
    trailingStop: 94,
    taxGate: null,
    reasonCodes: ["WEIGHT_ABOVE_BAND"],
    missingInputs: [],
    status: "open",
    createdAt: "2026-11-10T22:00:00.000Z",
    updatedAt: "2026-11-10T22:00:00.000Z",
  };
  assert.equal(RepositionProposalSchema.safeParse(proposal).success, false);
  assert.equal(
    RepositionProposalSchema.safeParse({
      ...proposal,
      state: "HOLD",
      proposedAction: {
        ...proposal.proposedAction,
        action: "none",
        side: null,
        notional: null,
        targetWeightPct: null,
        basis: "no_trade",
      },
    }).success,
    true,
  );
});

test("trade-call contracts carry dollar-volume liquidity and source provenance", () => {
  const request = CreateTradeCallRequestSchema.parse({
    ticker: "NVDA",
    minimumDollarVolume: 500_000,
  });
  assert.equal(request.minimumDollarVolume, 500_000);
  assert.equal(request.minimumLiquidity, undefined);

  const legacySource = TradeCallSourceSchema.parse({
    field: "ohlcv",
    source: "ALPACA_STATIC_SAMPLE",
    timestamp: "2026-06-21T20:00:00Z",
    urlOrFeedId: "alpaca-bars-nvda-1day",
  });
  assert.deepEqual(legacySource.providerRequestIds, []);
  assert.equal(
    TradeCallSourceSchema.safeParse({
      field: "sma_20",
      source: "MARKET_DAILY_FEATURES",
      timestamp: "2026-11-09T21:35:00Z",
      urlOrFeedId: "market_daily_features:NVDA:2026-11-09:abc",
      provider: "ALPACA",
      feed: "iex",
      providerRequestIds: ["alpaca-x-request-1"],
    }).success,
    true,
  );

  const payload = {
    kind: "verified_trade_call",
    run_id: "tc-platform-account-id-nvda-20261110",
    ticker: "NVDA",
    timeframe: "swing",
    strategy_type: "long_only",
    minimum_rr: 2,
    risk_per_trade_pct: 0.5,
    max_spread_pct: 0.5,
    minimum_dollar_volume: 500_000,
    require_human_approval: true,
    account_inputs: {
      risk_policy: {
        paper_only: true,
        no_shorting: true,
        no_options: true,
        max_single_position_pct: 10,
        data_freshness_tolerance_minutes: 15,
      },
      position: { quantity: 0, as_of: "2026-11-10T13:55:00Z" },
      asset_validation: {
        validated_at: "2026-11-10T13:59:00Z",
        request_id: "alpaca-assets-paper-nvda",
      },
    },
  };
  assert.equal(VerifiedTradeCallJobPayloadSchema.safeParse(payload).success, true);
  assert.equal(
    VerifiedTradeCallJobPayloadSchema.safeParse({ ...payload, demo: true }).success,
    true,
  );
  assert.equal(
    VerifiedTradeCallJobPayloadSchema.safeParse({
      ...payload,
      account_inputs: { ...payload.account_inputs, extra: true },
    }).success,
    false,
  );
});

test("trade-call plan fields and sizing account inputs match the API payload", () => {
  const trigger = TradeCallTriggerSchema.parse({
    condition: "Close above the 28-session base high.",
    level: 151.76,
    observedClose: 152.24,
    sessionDate: "2026-11-09",
    met: true,
    parametersVersion: 1,
    evidence: { baseSessions: 28, baseHigh: 151.7634, breakdownSession: null },
  });
  assert.equal(trigger.evidence.baseSessions, 28);

  const sizeHint = {
    method: "fixed_fractional_risk",
    entryPrice: 152.57,
    invalidationPrice: 150.15,
    riskPerShare: 2.42,
    riskPctPerShare: 1.59,
    riskPerTradePct: 0.5,
    accountEquity: 100000,
    riskBudget: 500,
    riskBasedShares: 206,
    caps: [
      {
        name: "max_single_position_pct",
        status: "EVALUATED",
        limitPct: 10,
        maxShares: 65,
        applied: true,
      },
      {
        name: "cash_buffer_pct",
        status: "UNAVAILABLE",
        limitPct: 5,
        maxShares: null,
        applied: false,
      },
    ],
    appliedCaps: ["max_single_position_pct"],
    regime: "not_configured",
    regimeSizeMultiplier: 1,
    shares: 65,
    positionValue: 9917.05,
    positionPctOfEquity: 9.92,
    reasonCodes: ["CASH_BALANCE_UNAVAILABLE"],
  };
  assert.equal(TradeCallSizeHintSchema.safeParse(sizeHint).success, true);
  assert.equal(
    TradeCallSizeHintSchema.safeParse({ ...sizeHint, shares: -1 }).success,
    false,
  );

  assert.equal(
    TradeCallEventCheckSchema.safeParse({
      status: "NOT_CONFIGURED",
      avoidEarningsWindow: true,
      source: null,
      earningsDatesInWindow: [],
      reasonCodes: ["EVENT_CHECK_NOT_CONFIGURED"],
    }).success,
    true,
  );
  assert.equal(
    TradeCallRiskRewardSchema.safeParse({
      riskPerShare: 2.42,
      rewardToT1: 5.36,
      rewardToT2: null,
      rrToT1: 2.21,
      rrToT2: null,
      entryPrice: 152.57,
      invalidationPrice: 150.15,
      downsidePct: 1.59,
      upsidePctToT1: 3.51,
      upsidePctToT2: null,
    }).success,
    true,
  );

  const payload = {
    kind: "verified_trade_call",
    run_id: "tc-platform-account-id-nvda-20261110",
    ticker: "NVDA",
    timeframe: "swing",
    strategy_type: "long_only",
    minimum_rr: 2,
    risk_per_trade_pct: 0.5,
    max_spread_pct: 0.5,
    require_human_approval: true,
    avoid_earnings_window: true,
    account_inputs: {
      risk_policy: {
        paper_only: true,
        no_shorting: true,
        no_options: true,
        max_single_position_pct: 10,
        data_freshness_tolerance_minutes: 15,
      },
      position: { quantity: 0, as_of: "2026-11-10T13:55:00Z" },
      asset_validation: {
        validated_at: "2026-11-10T13:59:00Z",
        request_id: "alpaca-assets-paper-nvda",
      },
      sizing: {
        equity: 100000,
        cash_balance: 60000,
        position_market_value: 0,
        cash_buffer_pct: 5,
        strategy_allocation_limit_pct: 10,
        strategy_remaining_budget_value: 10000,
      },
    },
  };
  assert.equal(VerifiedTradeCallJobPayloadSchema.safeParse(payload).success, true);
  assert.equal(
    VerifiedTradeCallJobPayloadSchema.safeParse({
      ...payload,
      avoid_earnings_window: "yes",
    }).success,
    false,
  );
});

test("trade-call role records carry status, labels, as-of times, and missing inputs", () => {
  const record = {
    role: "risk",
    status: "conditional",
    confidence: "medium",
    dataAsOf: {
      marketDailyFeaturesIex: "2026-11-09T21:35:00Z",
      alpacaLatestQuoteIex: "2026-11-09T20:59:59Z",
    },
    proposedActions: [
      {
        id: "risk-1",
        action: "buy",
        account: null,
        security: "NVDA",
        amount: null,
        dependsOn: ["technical-1"],
      },
    ],
    missingInputs: ["earnings_calendar"],
    openQuestions: [],
    reasonCodes: ["LIQUIDITY_FEED_IEX", "RISK_LABEL_MODERATE"],
    summary: "Checked spread 0.05% vs limit 0.5%.",
  };
  assert.equal(TradeCallRoleRecordSchema.safeParse(record).success, true);
  assert.equal(
    TradeCallRoleRecordSchema.safeParse({ ...record, status: "PASS" }).success,
    false,
  );
  assert.equal(
    TradeCallRoleRecordSchema.safeParse({ ...record, confidence: "high" }).success,
    false,
  );
  assert.equal(
    TradeCallRoleRecordSchema.safeParse({
      ...record,
      proposedActions: [{ ...record.proposedActions[0], action: "short" }],
    }).success,
    false,
  );

  const columns = {
    setupType: null,
    relativeStrengthPercentile: 62.5,
    rewardRiskT1: 1.8,
    atrPct: 2.1,
    dollarVolume: 25_000_000,
    distanceToInvalidationPct: 4.2,
    distanceToInvalidationBasis: "plan_invalidation",
    eventFlag: null,
    cohortSize: 58,
    cohortFingerprint: "a".repeat(64),
  };
  assert.equal(TradeCallRankingColumnsSchema.safeParse(columns).success, true);
  assert.equal(
    TradeCallConfidenceCapSchema.safeParse({
      label: "lower",
      maxScore: null,
      reasonCodes: ["EVENT_CHECK_NOT_CONFIGURED"],
    }).success,
    true,
  );
});

test("plan outcome jobs and setup calibration keep sources and the sample gate", () => {
  assert.equal(WorkerJobNameSchema.safeParse("plan_outcomes").success, true);
  const envelope = (payload) => ({
    schema_version: 1,
    job_id: "job-po-1",
    job_name: "plan_outcomes",
    queue_name: "stakes:plan_outcomes",
    platform_account_id: "platform-account-1",
    requested_by_user_id: "user-1",
    trace_id: "trace-1",
    request_key: "platform-account-1:po-1:plan_outcomes",
    payload,
  });
  assert.equal(WorkerJobEnvelopeSchema.safeParse(envelope({})).success, true);
  assert.equal(
    WorkerJobEnvelopeSchema.safeParse(envelope({ session_date: "2026-11-10" }))
      .success,
    true,
  );
  assert.equal(
    WorkerJobEnvelopeSchema.safeParse(envelope({ symbol: "NVDA" })).success,
    false,
  );
  assert.equal(
    PlanOutcomeRunQueuedSchema.safeParse({
      runId: "po-1",
      platformAccountId: "platform-account-1",
      status: "queued",
      sessionDate: null,
      jobId: "job-po-1",
      queueName: "stakes:plan_outcomes",
      requestKey: "platform-account-1:po-1:plan_outcomes",
      traceId: "trace-1",
      createdAt: "2026-11-10T22:00:00Z",
    }).success,
    true,
  );

  const live = {
    source: "live",
    setupType: "pullback_trend",
    regimeAtEntry: "risk_on",
    parametersVersion: 1,
    n: 212,
    enteredN: 212,
    fillRate: 1.0,
    t1BeforeStopRate: 0.54,
    stopRate: 0.3,
    expiredUnfilledRate: 0.0,
    horizonExpiryRate: 0.1,
    abandonedRate: 0.0,
    medianMfePct: 3.2,
    medianMaePct: 1.1,
    medianMfeR: 1.4,
    medianMaeR: 0.5,
    outcomeCounts: { t1_hit: 100, t2_hit: 14, stopped: 64, expired: 21, abandoned: 13 },
    windowDays: 365,
    windowStart: "2025-11-11",
    windowEnd: "2026-11-10",
    backtestReference: null,
    computedAt: "2026-11-10T22:00:00Z",
    meetsMinimumSample: true,
    display: "T1 before stop: 54%, n = 212, pullback_trend in risk_on, live outcomes",
  };
  assert.equal(SetupCalibrationSchema.safeParse(live).success, true);
  assert.equal(
    SetupCalibrationSchema.safeParse({ ...live, enteredN: 49 }).success,
    false,
  );
  assert.equal(
    SetupCalibrationSchema.safeParse({
      ...live,
      enteredN: 49,
      meetsMinimumSample: false,
    }).success,
    false,
  );
  assert.equal(
    SetupCalibrationSchema.safeParse({
      ...live,
      enteredN: 49,
      meetsMinimumSample: false,
      display: null,
    }).success,
    true,
  );
  assert.equal(
    SetupCalibrationSchema.safeParse({ ...live, source: "backtest" }).success,
    false,
  );
  assert.equal(
    SetupCalibrationListSchema.safeParse({
      platformAccountId: "platform-account-1",
      minimumSample: 50,
      backtestPrior: "AVAILABLE",
      backtestPriorReason: null,
      plansSkippedByReason: {},
      rows: [live],
    }).success,
    true,
  );
  assert.equal(
    SetupCalibrationListSchema.safeParse({
      platformAccountId: "platform-account-1",
      minimumSample: 50,
      backtestPrior: "NOT_CONFIGURED",
      backtestPriorReason: "BACKTEST_EXECUTOR_NOT_CONFIGURED",
      plansSkippedByReason: { PRICE_ADJUSTMENT_CHANGED: 2 },
      rows: [live],
    }).success,
    true,
  );

  const hitRate = {
    label: "T1 before stop",
    rate: 0.54,
    ratePct: 54,
    n: 212,
    source: "live",
    setupType: "pullback_trend",
    regime: "risk_on",
    parametersVersion: 1,
    windowStart: "2025-11-11",
    windowEnd: "2026-11-10",
    display: live.display,
  };
  assert.equal(TradeCallHitRateSchema.safeParse(hitRate).success, true);
  assert.equal(
    TradeCallHitRateSchema.safeParse({ ...hitRate, n: 49 }).success,
    false,
  );
});

test("market scan job, fan-out trade calls, and scan runs share contracts", () => {
  const scanEnvelope = {
    schema_version: 1,
    attempts: 0,
    job_id: "job-0123456789abcdef",
    job_name: "market_scan",
    queue_name: "stakes:market_scan",
    platform_account_id: "platform-account-1",
    requested_by_user_id: "system",
    trace_id: "market-scan-2026-11-10-0123456789abcdef",
    request_key: "platform-account-1:market-scan:2026-11-10",
    payload: {
      session_date: "2026-11-10",
      universe_id: "platform_default",
      max_finalists: 10,
    },
  };
  assert.equal(WorkerJobEnvelopeSchema.safeParse(scanEnvelope).success, true);
  assert.equal(
    MarketScanJobPayloadSchema.safeParse({
      ...scanEnvelope.payload,
      filter_overrides: { min_close: 5 },
    }).success,
    false,
  );
  assert.equal(
    MarketScanJobPayloadSchema.safeParse({
      ...scanEnvelope.payload,
      filter_overrides: { min_atr_pct: 6, max_atr_pct: 3 },
    }).success,
    false,
  );

  const scanRunId = "scan-0123456789abcdef0123456789abcdef";
  assert.equal(
    VerifiedTradeCallJobPayloadSchema.safeParse({
      kind: "verified_trade_call",
      run_id: "tc-platform-account-1-msft-20261110-1a2b3c4d",
      ticker: "MSFT",
      timeframe: "swing",
      strategy_type: "long_only",
      minimum_rr: 2,
      risk_per_trade_pct: 0.5,
      max_spread_pct: 0.5,
      require_human_approval: true,
      avoid_earnings_window: true,
      scan_run_id: scanRunId,
    }).success,
    true,
  );

  assert.equal(
    CreateScanRequestSchema.safeParse({ filterOverrides: { minClose: 9 } })
      .success,
    false,
  );
  const run = ScanRunSchema.parse({
    scanRunId,
    platformAccountId: "platform-account-1",
    sessionDate: "2026-11-10",
    universeId: "platform_default",
    universeSize: 72,
    universeSources: { watchlist: ["PLTR"], held: [] },
    feed: "iex",
    regime: "risk_off",
    regimeInputsHash: "a".repeat(64),
    maxFinalists: 10,
    filterOverrides: {},
    filters: { minClose: 10 },
    matchCount: 0,
    exclusions: [
      {
        symbol: "MSFT",
        reasonCode: "REGIME_RISK_OFF",
        detail: "NEW_ENTRIES_BLOCKED",
        value: "pullback_trend",
      },
    ],
    candidates: [],
    finalists: [],
    fanOut: [],
    status: "completed",
    errorCode: null,
    startedAt: "2026-11-10T21:45:00Z",
    completedAt: "2026-11-10T21:45:02Z",
    createdAt: "2026-11-10T21:45:00Z",
  });
  assert.equal(run.exclusions[0].reasonCode, "REGIME_RISK_OFF");
});

test("pre-open check jobs require one session date", () => {
  assert.equal(WorkerJobNameSchema.safeParse("pre_open_check").success, true);
  const envelope = (payload) => ({
    schema_version: 1,
    job_id: "job-0123456789abcdef",
    job_name: "pre_open_check",
    queue_name: "stakes:pre_open_check",
    platform_account_id: "platform-market-data",
    requested_by_user_id: "system",
    trace_id: "pre-open-check-2026-11-10",
    request_key: "pre-open:2026-11-10",
    payload,
  });
  assert.equal(
    WorkerJobEnvelopeSchema.safeParse(envelope({ session_date: "2026-11-10" }))
      .success,
    true,
  );
  assert.equal(WorkerJobEnvelopeSchema.safeParse(envelope({})).success, false);
  assert.equal(
    WorkerJobEnvelopeSchema.safeParse(
      envelope({ session_date: "2026-11-10", symbol: "NVDA" }),
    ).success,
    false,
  );
});

test("trade plans parse the stored trigger evidence, targets, and size hint", () => {
  const plan = {
    id: "tp-1",
    platformAccountId: "platform-account-1",
    decisionRunId: "tc-1",
    scanRunId: null,
    symbol: "NVDA",
    setupType: "breakout_base",
    trigger: {
      condition: "Close above the 28-session base high.",
      level: 149.76,
      observedClose: 150.24,
      sessionDate: "2026-06-21",
      met: true,
      parametersVersion: 1,
      evidence: { baseSessions: 28, baseHigh: 149.7634 },
    },
    entryLow: 149.76,
    entryHigh: 150.57,
    invalidationPrice: 148.15,
    invalidationBasis: "BASE_HIGH_MINUS_ATR",
    targets: [
      { label: "T1", price: 155.93, basis: "MEASURED_MOVE", expectedGainPct: 3.56 },
    ],
    sizeHint: {
      method: "fixed_fractional_risk",
      entryPrice: 150.57,
      invalidationPrice: 148.15,
      riskPerShare: 2.42,
      riskPctPerShare: 1.61,
      riskPerTradePct: 0.5,
      accountEquity: 248620,
      riskBudget: 1243.1,
      riskBasedShares: 513,
      caps: [
        {
          name: "max_single_position_pct",
          status: "EVALUATED",
          limitPct: 10,
          maxShares: 165,
          applied: true,
        },
      ],
      appliedCaps: ["max_single_position_pct"],
      regime: "risk_on",
      regimeSizeMultiplier: 1,
      shares: 165,
      positionValue: 24844.05,
      positionPctOfEquity: 9.99,
      reasonCodes: [],
    },
    eventCheck: "NOT_CONFIGURED",
    state: "ARMED",
    validUntil: "2026-07-06",
    parametersVersion: 1,
    createdAt: "2026-06-21T15:30:00Z",
    updatedAt: "2026-06-21T15:30:00Z",
  };
  const parsed = TradePlanSchema.parse(plan);
  assert.equal(parsed.trigger.evidence.baseSessions, 28);
  assert.equal(parsed.sizeHint.shares, 165);
  assert.equal(TradePlanSchema.safeParse({ ...plan, riskLabel: null }).success, false);
});
