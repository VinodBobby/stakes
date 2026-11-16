import assert from "node:assert/strict";
import test from "node:test";
import type { RepositionProposal, ScanRun, TradeCall, TradeCallSource } from "@stakes/contracts";
import {
  EMPTY_VALUE,
  confidenceLabelText,
  describeProposedAction,
  feedLabel,
  formatCompactMoney,
  formatFilterValue,
  formatMoney,
  formatNumber,
  formatPercent,
  formatSessionDate,
  formatTimestamp,
  humanizeCode,
  planEventReasonLabel,
  proposalCanPreview,
  requestErrorMessage,
  riskLabelText,
  scanStatusNotice,
  sourceLabel,
  taxGateLabel,
  tradeCallFeed,
} from "./recommendationPresentation.ts";

const forbidden = /\b(null|undefined|NaN)\b/;

test("missing labels render explicit unavailable text", () => {
  assert.equal(riskLabelText(null), "risk label unavailable");
  assert.equal(riskLabelText(undefined), "risk label unavailable");
  assert.equal(riskLabelText("moderate"), "moderate risk");
  assert.equal(confidenceLabelText(null), "confidence label unavailable");
  assert.equal(confidenceLabelText("lower"), "lower confidence");
});

test("formatters never print null, undefined, or NaN", () => {
  const outputs = [
    formatMoney(null),
    formatMoney(undefined),
    formatMoney(Number.NaN),
    formatCompactMoney(Number.POSITIVE_INFINITY),
    formatPercent(null),
    formatNumber(undefined),
    formatSessionDate(null),
    formatSessionDate("not-a-date"),
    formatTimestamp(null),
    formatTimestamp("garbage"),
    humanizeCode(null),
    formatFilterValue(null),
    formatFilterValue({}),
  ];
  for (const output of outputs) {
    assert.equal(output, EMPTY_VALUE);
    assert.doesNotMatch(output, forbidden);
  }
  assert.equal(formatMoney(1840.25), "$1,840.25");
  assert.equal(formatPercent(14.6), "14.6%");
  assert.equal(formatCompactMoney(3.2e10), "$32B");
  assert.equal(formatSessionDate("2026-11-10"), "Nov 10, 2026");
});

test("codes and filter keys read as plain words", () => {
  assert.equal(humanizeCode("PRICE_BELOW_MIN"), "price below min");
  assert.equal(humanizeCode("minAvgDollarVolume20"), "min avg dollar volume 20");
  assert.equal(formatFilterValue(20000000), "20,000,000");
});

test("plan event reasons name the pre-open check and fall back to plain words", () => {
  assert.equal(
    planEventReasonLabel("PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE"),
    "pre-open quote gapped above the entry zone",
  );
  assert.equal(planEventReasonLabel("PRE_OPEN_PLAN_EXPIRED"), "plan expired before the open");
  assert.equal(planEventReasonLabel("CLOSE_BELOW_INVALIDATION"), "close below invalidation");
  assert.equal(planEventReasonLabel(null), humanizeCode(null));
});

test("feed labels flag IEX, demo fixtures, and unreported feeds", () => {
  assert.deepEqual(feedLabel("iex"), { text: "IEX feed: partial-market volume", tone: "warn" });
  assert.deepEqual(feedLabel("static"), { text: "Demo data: static fixture", tone: "warn" });
  assert.deepEqual(feedLabel(null), { text: "Feed not reported", tone: "warn" });
  assert.equal(feedLabel("sip").tone, "neutral");

  const demo = { source: "DEMO_FIXTURE", feed: "static" } as TradeCallSource;
  const live = { source: "MARKET_DAILY_FEATURES", feed: "iex" } as TradeCallSource;
  assert.equal(sourceLabel(demo), "Demo fixture");
  assert.equal(sourceLabel(live), "market daily features");
  assert.equal(tradeCallFeed({ sources: [{ ...live, feed: null }, live] } as TradeCall), "iex");
  assert.equal(tradeCallFeed({ sources: [] } as unknown as TradeCall), null);
});

function proposal(overrides: Partial<RepositionProposal> = {}): RepositionProposal {
  return {
    status: "open",
    taxGate: null,
    proposedAction: {
      action: "buy",
      side: "buy",
      notional: 650,
      targetWeightPct: 6,
    },
    ...overrides,
  } as RepositionProposal;
}

test("preview is offered only for open proposals with a side and target", () => {
  assert.equal(proposalCanPreview(proposal()), true);
  assert.equal(proposalCanPreview(proposal({ status: "superseded" })), false);
  assert.equal(
    proposalCanPreview(
      proposal({
        proposedAction: { action: "none", side: null, notional: null, targetWeightPct: null },
      } as Partial<RepositionProposal>),
    ),
    false,
  );
  assert.equal(
    proposalCanPreview(
      proposal({
        proposedAction: { action: "sell", side: "sell", notional: null, targetWeightPct: null },
      } as Partial<RepositionProposal>),
    ),
    false,
  );
});

test("proposed actions describe size without inventing missing numbers", () => {
  const buy = proposal().proposedAction;
  assert.equal(describeProposedAction(buy), "Buy about $650.00 toward 6.0% weight");
  assert.equal(
    describeProposedAction({ ...buy, action: "sell", notional: null, targetWeightPct: null, quantityEstimate: 9.5 }),
    "Sell size unavailable (est. 9.5 shares)",
  );
  assert.equal(describeProposedAction({ ...buy, action: "none" }), "No trade proposed");
});

test("tax gate and scan status copy distinguish missing data", () => {
  assert.equal(taxGateLabel(proposal()).text, "No sale, not required");
  assert.equal(
    taxGateLabel(proposal({ taxGate: { status: "conditional" } } as Partial<RepositionProposal>)).text,
    "Conditional: inputs missing",
  );
  assert.equal(scanStatusNotice({ status: "completed" } as ScanRun), null);
  assert.match(scanStatusNotice({ status: "running" } as ScanRun) ?? "", /not finished/);
  assert.match(
    scanStatusNotice({ status: "failed", errorCode: "FEATURES_STALE" } as ScanRun) ?? "",
    /features stale/,
  );
  assert.doesNotMatch(scanStatusNotice({ status: "failed", errorCode: null } as ScanRun) ?? "", forbidden);
});

test("network failures read as an unreachable API", () => {
  assert.equal(requestErrorMessage(new TypeError("Failed to fetch")), "Could not reach the Stakes API.");
  assert.equal(requestErrorMessage(new Error("API request failed: 503")), "API request failed: 503");
  assert.equal(
    requestErrorMessage(new Error("REPOSITION_STRATEGY_POLICY_REQUIRED")),
    "The API declined the request: reposition strategy policy required.",
  );
  assert.equal(requestErrorMessage("boom"), "The request failed.");
});
