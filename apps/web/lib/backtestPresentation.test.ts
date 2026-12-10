import assert from "node:assert/strict";
import test from "node:test";
import {
  backtestMovingAverageWindows,
  formatBenchmarkDelta,
} from "./backtestPresentation.ts";

test("backtest charts use the saved entry and exit windows", () => {
  assert.deepEqual(
    backtestMovingAverageWindows({
      entryMovingAverageDays: 50,
      exitMovingAverageDays: 20,
    }),
    { entryDays: 50, exitDays: 20 },
  );
  assert.deepEqual(
    backtestMovingAverageWindows({ entry_moving_average_days: 50 }),
    { entryDays: 50, exitDays: 1 },
  );
  assert.equal(backtestMovingAverageWindows({}), null);
});

test("benchmark delta presentation distinguishes pending and unavailable", () => {
  assert.equal(formatBenchmarkDelta("queued", null), "Pending");
  assert.equal(formatBenchmarkDelta("running", null), "Pending");
  assert.equal(formatBenchmarkDelta("failed", null), "Unavailable");
  assert.equal(formatBenchmarkDelta("cancelled", null), "Unavailable");
});

test("benchmark delta presentation preserves signed and zero values", () => {
  assert.equal(formatBenchmarkDelta("completed", 4.5), "+4.5%");
  assert.equal(formatBenchmarkDelta("completed", -4.5), "-4.5%");
  assert.equal(formatBenchmarkDelta("completed", 0), "0.0%");
  assert.equal(formatBenchmarkDelta("completed", -0.004), "0.0%");
});
