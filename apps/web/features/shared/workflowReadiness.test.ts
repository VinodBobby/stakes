import assert from "node:assert/strict";
import test from "node:test";

import { getWorkflowReadinessSummary } from "./workflowReadiness.ts";

const items = [
  { status: "complete" as const },
  { status: "blocked" as const },
  { status: "error" as const },
  { status: "pending" as const },
];

test("loading readiness does not expose provisional blockers", () => {
  assert.deepEqual(getWorkflowReadinessSummary(items, true), {
    completedCount: 0,
    blockedCount: 0,
    errorCount: 0,
    isLoading: true,
  });
});

test("settled readiness reports completed, blocked, and error counts", () => {
  assert.deepEqual(getWorkflowReadinessSummary(items, false), {
    completedCount: 1,
    blockedCount: 2,
    errorCount: 1,
    isLoading: false,
  });
});
