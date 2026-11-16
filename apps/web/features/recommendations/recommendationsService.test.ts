import assert from "node:assert/strict";
import test from "node:test";
import type {
  RepositionPaperPreview,
  ScanRun,
  TradeCall,
  TradePlan,
  TradePlanEvent,
} from "@stakes/contracts";
import {
  createRecommendationsService,
  type RecommendationsApiClient,
} from "./recommendationsService.ts";

const accountId = "account-1";
const token = "test-token";

const scan = { scanRunId: "scan-1" } as ScanRun;
const plan = { id: "plan-1", decisionRunId: "tc-1" } as TradePlan;
const event = { id: "event-1", planId: "plan-1" } as TradePlanEvent;
const tradeCall = { runId: "tc-1", riskLabel: null } as TradeCall;
const preview = { taxGateStatus: "conditional" } as RepositionPaperPreview;

function recordingClient(overrides: Partial<RecommendationsApiClient> = {}) {
  const calls: Array<[string, unknown[]]> = [];
  const record =
    <T>(name: string, value: T) =>
    async (...args: unknown[]) => {
      calls.push([name, args]);
      return value;
    };
  const client: RecommendationsApiClient = {
    scans: record("scans", [scan]),
    tradePlans: record("tradePlans", [plan]),
    tradePlanEvents: record("tradePlanEvents", [event]),
    tradeCall: record("tradeCall", tradeCall),
    repositionProposals: record("repositionProposals", []),
    repositionProposalPaperPreview: record("repositionProposalPaperPreview", preview),
    ...overrides,
  };
  return { client, calls };
}

test("latest scan is the newest run, or null when none has run", async () => {
  const { client } = recordingClient();
  assert.equal(await createRecommendationsService(client).loadLatestScan(accountId, token), scan);

  const empty = recordingClient({ scans: async () => [] });
  assert.equal(await createRecommendationsService(empty.client).loadLatestScan(accountId), null);
});

test("plan detail loads state history and the linked trade call", async () => {
  const { client, calls } = recordingClient();

  const detail = await createRecommendationsService(client).loadPlanDetail(accountId, plan, token);

  assert.deepEqual(detail, { events: [event], tradeCall });
  assert.deepEqual(calls, [
    ["tradePlanEvents", [accountId, "plan-1", token]],
    ["tradeCall", [accountId, "tc-1", token]],
  ]);
});

test("holdings review loads open proposals only", async () => {
  const { client, calls } = recordingClient();

  await createRecommendationsService(client).loadRepositionProposals(accountId, token);

  assert.deepEqual(calls, [["repositionProposals", [accountId, { status: "open" }, token]]]);
});

test("paper preview calls only the proposal paper-preview endpoint", async () => {
  const { client, calls } = recordingClient();

  const result = await createRecommendationsService(client).createProposalPaperPreview(
    accountId,
    "proposal-1",
    token,
  );

  assert.equal(result, preview);
  assert.deepEqual(calls, [["repositionProposalPaperPreview", [accountId, "proposal-1", token]]]);
});

test("load failures reject instead of resolving to empty data", async () => {
  const failing = async () => {
    throw new Error("API request failed: 503");
  };
  const service = createRecommendationsService(
    recordingClient({
      scans: failing,
      tradePlans: failing,
      tradeCall: failing,
      repositionProposals: failing,
      repositionProposalPaperPreview: failing,
    }).client,
  );

  for (const load of [
    () => service.loadLatestScan(accountId),
    () => service.loadTradePlans(accountId),
    () => service.loadPlanDetail(accountId, plan),
    () => service.loadRepositionProposals(accountId),
    () => service.createProposalPaperPreview(accountId, "proposal-1"),
  ]) {
    await assert.rejects(load, { message: "API request failed: 503" });
  }
});
