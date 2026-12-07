import assert from "node:assert/strict";
import test from "node:test";

import {
  decisionPriceHistoryRange,
  marketDateOnly,
  paperOrderPriceHistoryRange,
} from "./priceHistory.ts";

test("decision price history ends before the selected decision date", () => {
  const expectedRange = { startDate: "2024-05-12", endDate: "2026-05-12" };
  assert.deepEqual(
    decisionPriceHistoryRange("2026-05-13T15:05:00Z"),
    expectedRange,
  );
  assert.deepEqual(
    decisionPriceHistoryRange("2026-05-14T00:30:00Z"),
    expectedRange,
  );
});

test("decision price history rejects an invalid timestamp", () => {
  assert.equal(decisionPriceHistoryRange("not-a-date"), null);
  assert.equal(decisionPriceHistoryRange("2026-02-31T15:05:00Z"), null);
  assert.equal(marketDateOnly("not-a-date"), "");
});

test("price history periods subtract calendar months and clamp month ends", () => {
  assert.deepEqual(
    decisionPriceHistoryRange("2026-04-01T15:00:00Z", "1M"),
    { startDate: "2026-02-28", endDate: "2026-03-31" },
  );
  assert.deepEqual(
    decisionPriceHistoryRange("2026-05-13T15:05:00Z", "6M"),
    { startDate: "2025-11-12", endDate: "2026-05-12" },
  );
});

test("paper-order history avoids the active New York market date", () => {
  assert.deepEqual(
    paperOrderPriceHistoryRange("1Y", new Date("2026-12-07T04:56:00Z")),
    { startDate: "2025-12-05", endDate: "2026-12-05" },
  );
  assert.deepEqual(
    paperOrderPriceHistoryRange("3M", new Date("2026-12-07T04:56:00Z")),
    { startDate: "2026-09-05", endDate: "2026-12-05" },
  );
});
