import assert from "node:assert/strict";
import test from "node:test";

import {
  PilotEnrollmentSchema,
  ReleaseGateReadinessResponseSchema,
} from "./src/index.ts";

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
