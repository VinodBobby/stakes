import assert from "node:assert/strict";
import test from "node:test";

import {
  AuditEventSchema,
  MeResponseSchema,
  ErrorEnvelopeSchema,
  PaperOrderPreviewSchema,
  PilotEnrollmentSchema,
  ReleaseGateReadinessResponseSchema,
  VerifiedTradeCallJobPayloadSchema,
  WorkerJobEnvelopeSchema,
} from "./src/index.ts";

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

test("versioned worker envelopes reject unknown fields", () => {
  const result = WorkerJobEnvelopeSchema.safeParse({
    schemaVersion: 1,
    jobName: "backtest",
    jobId: "job-1",
    context: {
      platformAccountId: "account-1",
      requestedByUserId: "user-1",
      traceId: "trace-1",
    },
    payload: {},
    unexpected: true,
  });

  assert.equal(result.success, false);
});

test("typed worker payloads reject invalid symbols and extra fields", () => {
  const result = VerifiedTradeCallJobPayloadSchema.safeParse({
    kind: "verified_trade_call",
    runId: "run-1",
    ticker: "BAD!",
    timeframe: "swing",
    strategyType: "long_only",
    minimumRr: 2,
    riskPerTradePct: 0.5,
    maxSpreadPct: 0.5,
    minimumLiquidity: 1_000_000,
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
