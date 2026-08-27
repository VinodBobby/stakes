import assert from "node:assert/strict";
import test from "node:test";

import {
  idleRequestState,
  isCurrentPendingRequest,
  isRequestPending,
  pendingRequestState,
  requestStateMapHasPending,
  type RequestState,
} from "./requestState.ts";

test("request states distinguish idle and pending work", () => {
  const idle = idleRequestState<string>();
  const pending = pendingRequestState<string>(7);

  assert.equal(idle.status, "idle");
  assert.equal(isRequestPending(idle), false);
  assert.equal(pending.status, "pending");
  assert.equal(pending.requestId, 7);
  assert.equal(isRequestPending(pending), true);
});

test("request state maps expose only the requested pending key", () => {
  const states: Record<string, RequestState<null>> = {
    credentialA: pendingRequestState(1),
    credentialB: {
      status: "success",
      data: null,
      completedAt: "2026-08-27T21:00:00.000Z",
    },
  };

  assert.equal(requestStateMapHasPending(states, "credentialA"), true);
  assert.equal(requestStateMapHasPending(states, "credentialB"), false);
  assert.equal(requestStateMapHasPending(states, "missing"), false);
});

test("an older overlapping request cannot settle the newer request", () => {
  const current = pendingRequestState<string>(2);

  assert.equal(isCurrentPendingRequest(current, 1), false);
  assert.equal(isCurrentPendingRequest(current, 2), true);
});

test("validation and sync request maps keep independent pending work", () => {
  const validationStates: Record<string, RequestState<null>> = {
    credentialA: pendingRequestState(1),
  };
  const syncStates: Record<string, RequestState<null>> = {
    credentialA: pendingRequestState(2),
  };

  assert.equal(
    isCurrentPendingRequest(validationStates.credentialA, 1),
    true,
  );
  assert.equal(isCurrentPendingRequest(syncStates.credentialA, 2), true);
  assert.equal(
    isCurrentPendingRequest(validationStates.credentialA, 2),
    false,
  );
  assert.equal(isCurrentPendingRequest(syncStates.credentialA, 1), false);
});
