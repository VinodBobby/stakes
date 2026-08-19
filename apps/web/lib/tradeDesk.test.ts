import assert from "node:assert/strict";
import test from "node:test";

import {
  getTradeDeskAllocationBySymbol,
  getTradeDeskEnvironmentLabel,
  getTradeDeskOrderSource,
  getTradeDeskSnapshotCoverage,
} from "./tradeDesk.ts";

const snapshot = (accountId: string, asOf: string, marketValue: number) => ({
  connectedFinancialAccountId: accountId,
  asOf,
  holdings: [{ symbol: "AAPL", marketValue }],
});

test("latest snapshot coverage detects missing accounts", () => {
  const coverage = getTradeDeskSnapshotCoverage(
    [
      { id: "paper-1", nickname: "Paper Lab" },
      { id: "paper-2", nickname: "ETF Paper" },
    ],
    [snapshot("paper-1", "2026-08-19T12:00:00Z", 100)],
  );

  assert.equal(coverage.incomplete, true);
  assert.equal(coverage.complete, false);
  assert.equal(coverage.currentSnapshots.length, 1);
});

test("snapshot coverage excludes orphan account snapshots", () => {
  const coverage = getTradeDeskSnapshotCoverage(
    [{ id: "paper-1", nickname: "Paper Lab" }],
    [
      snapshot("paper-1", "2026-08-19T12:00:00Z", 100),
      snapshot("orphan", "2026-08-19T12:00:00Z", 900),
    ],
  );

  assert.equal(coverage.complete, true);
  assert.deepEqual(
    coverage.currentSnapshots.map(
      (current) => current.connectedFinancialAccountId,
    ),
    ["paper-1"],
  );
});

test("allocation is unavailable until coverage is complete", () => {
  const holdings = [
    { symbol: "AAPL", marketValue: 250 },
    { symbol: "AAPL", marketValue: 250 },
  ];

  assert.equal(
    getTradeDeskAllocationBySymbol(holdings, 1000, false).get("AAPL"),
    null,
  );
  assert.equal(
    getTradeDeskAllocationBySymbol(holdings, 1000, true).get("AAPL"),
    50,
  );
});

test("environment labels distinguish executable live accounts", () => {
  assert.equal(getTradeDeskEnvironmentLabel("paper"), "Paper");
  assert.equal(
    getTradeDeskEnvironmentLabel("live_read_only"),
    "Live · read-only",
  );
  assert.equal(
    getTradeDeskEnvironmentLabel("live_executable"),
    "Live · executable",
  );
  assert.equal(getTradeDeskEnvironmentLabel("manual"), "Manual");
});

test("order source includes the connected account identity", () => {
  assert.equal(
    getTradeDeskOrderSource(
      "Alpaca",
      "account-1",
      new Map([["account-1", "Paper Lab"]]),
    ),
    "Alpaca · Paper Lab",
  );
  assert.equal(
    getTradeDeskOrderSource("Alpaca", "account-2", new Map()),
    "Alpaca · account-2",
  );
});
