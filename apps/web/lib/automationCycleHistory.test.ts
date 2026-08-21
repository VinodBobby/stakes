import assert from "node:assert/strict";
import test from "node:test";

import {
  appendAutomationCyclePage,
  automationCycleHistoryStatus,
} from "./automationCycleHistory.ts";

test("automation cycle history appends older pages without duplicates", () => {
  const result = appendAutomationCyclePage(
    [{ id: "newest" }, { id: "middle" }],
    { items: [{ id: "middle" }, { id: "oldest" }] },
  );

  assert.deepEqual(result, [
    { id: "newest" },
    { id: "middle" },
    { id: "oldest" },
  ]);
});

test("automation cycle history exposes the terminal state", () => {
  assert.equal(
    automationCycleHistoryStatus(true),
    "Older cycle history is available.",
  );
  assert.equal(
    automationCycleHistoryStatus(false),
    "No older cycle history is available.",
  );
});
