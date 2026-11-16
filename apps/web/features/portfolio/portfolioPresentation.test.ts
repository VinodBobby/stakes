import assert from "node:assert/strict";
import test from "node:test";
import type { PortfolioSnapshot } from "@stakes/contracts";

import { buildPortfolioTrendData } from "./portfolioPresentation.ts";

const snapshot = (
  accountId: string,
  asOf: string,
  totalEquity: number,
): PortfolioSnapshot =>
  ({
    connectedFinancialAccountId: accountId,
    asOf,
    totalEquity,
  }) as PortfolioSnapshot;

test("portfolio trend uses actual snapshot observations", () => {
  assert.deepEqual(
    buildPortfolioTrendData([
      snapshot("connected-1", "2026-05-01T15:00:00Z", 100),
      snapshot("connected-1", "2026-05-03T15:00:00Z", 115),
    ]),
    [
      { time: "2026-05-01", value: 100 },
      { time: "2026-05-03", value: 115 },
    ],
  );
});

test("portfolio trend sums account values after every account has history", () => {
  assert.deepEqual(
    buildPortfolioTrendData([
      snapshot("connected-1", "2026-05-01T15:00:00Z", 100),
      snapshot("connected-1", "2026-05-03T15:00:00Z", 120),
      snapshot("connected-2", "2026-05-02T15:00:00Z", 50),
      snapshot("connected-2", "2026-05-03T15:00:00Z", 55),
    ]),
    [
      { time: "2026-05-02", value: 150 },
      { time: "2026-05-03", value: 175 },
    ],
  );
});

test("portfolio trend stays empty without historical observations", () => {
  assert.deepEqual(buildPortfolioTrendData([]), []);
});
