import assert from "node:assert/strict";
import test from "node:test";
import { createRecommendationsService } from "./recommendationsService.ts";
import type {
  RepositionProposal,
  ScanRun,
  TradePlan,
  TradePlanEvent,
} from "@stakes/contracts";
import type { RecommendationsApiClient } from "./recommendationsService.ts";

const mockAccountId = "account-1";
const mockToken = "test-token";

const mockScan: ScanRun = {
  scanRunId: "scan-1",
  platformAccountId: mockAccountId,
  sessionDate: "2026-11-10",
  universeId: "default",
  universeSize: 100,
  universeSources: {},
  feed: "iex",
  regime: "risk_on",
  regimeInputsHash: "hash",
  maxFinalists: 5,
  filterOverrides: {},
  filters: {},
  matchCount: 10,
  exclusions: [],
  candidates: [],
  finalists: [],
  fanOut: [],
  status: "completed",
  errorCode: null,
  startedAt: "2026-11-10T10:00:00Z",
  completedAt: "2026-11-10T10:05:00Z",
  createdAt: "2026-11-10T10:00:00Z",
};

const mockPlan: TradePlan = {
  id: "plan-1",
  platformAccountId: mockAccountId,
  decisionRunId: "run-1",
  scanRunId: "scan-1",
  symbol: "AAPL",
  setupType: "breakout_base",
  trigger: { condition: "test", met: true },
  entryLow: 100,
  entryHigh: 105,
  invalidationPrice: 95,
  invalidationBasis: "base low",
  targets: [],
  sizeHint: {},
  eventCheck: "PASS",
  confidenceLabel: "medium",
  riskLabel: "moderate",
  roleRecords: [],
  sources: [],
  feed: null,
  asOf: null,
  state: "ARMED",
  validUntil: "2026-11-20",
  parametersVersion: 1,
  createdAt: "2026-11-10T10:00:00Z",
  updatedAt: "2026-11-10T10:00:00Z",
};

const mockEvent: TradePlanEvent = {
  id: "event-1",
  planId: "plan-1",
  platformAccountId: mockAccountId,
  fromState: null,
  toState: "ARMED",
  reasonCode: "TRIGGER_MET",
  observedPrice: 102,
  observedAt: "2026-11-10T10:00:00Z",
};

const mockProposal: RepositionProposal = {
  proposalId: "proposal-1",
  platformAccountId: mockAccountId,
  connectedFinancialAccountId: "account-1",
  reviewId: "review-1",
  sessionDate: "2026-11-10",
  symbol: "AAPL",
  state: "HOLD",
  currentWeight: 10,
  targetWeight: 10,
  bandLow: 8,
  bandHigh: 12,
  proposedAction: {
    id: "action-1",
    role: "holdings_review",
    side: null,
    notional: null,
    reasonCodes: [],
    action: "none",
    basis: "in band",
    security: "AAPL",
    targetWeightPct: 10,
    requiresUserPreview: true,
  },
  trailingStop: null,
  taxGate: null,
  reasonCodes: [],
  missingInputs: [],
  status: "open",
  lastPreviewId: null,
  createdAt: "2026-11-10T10:00:00Z",
  updatedAt: "2026-11-10T10:00:00Z",
};

test("recommendations service loads scans", async () => {
  const apiClient: RecommendationsApiClient = {
    scans: async () => [mockScan],
    scan: async () => mockScan,
    tradePlans: async () => [],
    tradePlan: async () => mockPlan,
    tradePlanEvents: async () => [],
    repositionProposals: async () => [],
    repositionProposal: async () => mockProposal,
  };
  const service = createRecommendationsService(apiClient);

  const result = await service.loadScans(mockAccountId, mockToken);

  assert.deepEqual(result, [mockScan]);
});

test("recommendations service propagates scans error", async () => {
  const apiClient: RecommendationsApiClient = {
    scans: async () => {
      throw new Error("API error");
    },
    scan: async () => mockScan,
    tradePlans: async () => [],
    tradePlan: async () => mockPlan,
    tradePlanEvents: async () => [],
    repositionProposals: async () => [],
    repositionProposal: async () => mockProposal,
  };
  const service = createRecommendationsService(apiClient);

  await assert.rejects(
    async () => service.loadScans(mockAccountId, mockToken),
    { message: "API error" },
  );
});

test("recommendations service propagates trade plans error", async () => {
  const apiClient: RecommendationsApiClient = {
    scans: async () => [],
    scan: async () => mockScan,
    tradePlans: async () => {
      throw new Error("Plans API error");
    },
    tradePlan: async () => mockPlan,
    tradePlanEvents: async () => [],
    repositionProposals: async () => [],
    repositionProposal: async () => mockProposal,
  };
  const service = createRecommendationsService(apiClient);

  await assert.rejects(
    async () => service.loadTradePlans(mockAccountId),
    { message: "Plans API error" },
  );
});

test("recommendations service loads trade plans", async () => {
  const apiClient: RecommendationsApiClient = {
    scans: async () => [],
    scan: async () => mockScan,
    tradePlans: async () => [mockPlan],
    tradePlan: async () => mockPlan,
    tradePlanEvents: async () => [],
    repositionProposals: async () => [],
    repositionProposal: async () => mockProposal,
  };
  const service = createRecommendationsService(apiClient);

  const result = await service.loadTradePlans(mockAccountId, { state: "ARMED" }, mockToken);

  assert.deepEqual(result, [mockPlan]);
});

test("recommendations service loads trade plan events", async () => {
  const apiClient: RecommendationsApiClient = {
    scans: async () => [],
    scan: async () => mockScan,
    tradePlans: async () => [],
    tradePlan: async () => mockPlan,
    tradePlanEvents: async () => [mockEvent],
    repositionProposals: async () => [],
    repositionProposal: async () => mockProposal,
  };
  const service = createRecommendationsService(apiClient);

  const result = await service.loadTradePlanEvents(mockAccountId, "plan-1", mockToken);

  assert.deepEqual(result, [mockEvent]);
});

test("recommendations service loads reposition proposals", async () => {
  const apiClient: RecommendationsApiClient = {
    scans: async () => [],
    scan: async () => mockScan,
    tradePlans: async () => [],
    tradePlan: async () => mockPlan,
    tradePlanEvents: async () => [],
    repositionProposals: async () => [mockProposal],
    repositionProposal: async () => mockProposal,
  };
  const service = createRecommendationsService(apiClient);

  const result = await service.loadRepositionProposals(mockAccountId, { status: "open" }, mockToken);

  assert.deepEqual(result, [mockProposal]);
});
