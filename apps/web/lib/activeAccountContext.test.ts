import assert from "node:assert/strict";
import test from "node:test";

import {
  invalidateActiveAccountSwitches,
  isCurrentAuthSessionGeneration,
  isSameAuthSessionToken,
  isResolvedActiveAccountContext,
  mayStartAuthSessionHydration,
  resolveActiveAccountId,
  shouldApplyActiveAccountSwitchResponse,
} from "./activeAccountContext.ts";

test("active account resolution uses the API effective account only", () => {
  assert.equal(resolveActiveAccountId("account-2"), "account-2");
  assert.equal(resolveActiveAccountId(null), null);
});

test("unresolved and unavailable contexts are not mutation-ready", () => {
  assert.equal(isResolvedActiveAccountContext("account-1", null, true), false);
  assert.equal(isResolvedActiveAccountContext(null, null, false), false);
  assert.equal(isResolvedActiveAccountContext("account-1", "account-1", false), true);
});

test("only the latest overlapping switch response may update context", () => {
  assert.equal(shouldApplyActiveAccountSwitchResponse(1, 2), false);
  assert.equal(shouldApplyActiveAccountSwitchResponse(2, 2), true);
});

test("a pending switch response is stale after a new session starts", async () => {
  let latestRequestId = 0;
  const staleRequestId = ++latestRequestId;
  const pendingResponse = Promise.resolve("account-a");

  latestRequestId = invalidateActiveAccountSwitches(latestRequestId);

  await pendingResponse;
  assert.equal(
    shouldApplyActiveAccountSwitchResponse(staleRequestId, latestRequestId),
    false,
  );
});

test("delayed hydration from an earlier session is ignored", async () => {
  let currentSessionGeneration = 0;
  const sessionAGeneration = ++currentSessionGeneration;
  const delayedHydration = Promise.resolve("user-a");

  currentSessionGeneration += 1;

  await delayedHydration;
  assert.equal(
    isCurrentAuthSessionGeneration(
      sessionAGeneration,
      currentSessionGeneration,
    ),
    false,
  );
});

test("a delayed initial session cannot start after a newer sign-in", async () => {
  const delayedInitialSession = Promise.resolve("session-a");
  const currentSessionToken = "session-b";

  assert.equal(
    mayStartAuthSessionHydration(
      await delayedInitialSession,
      currentSessionToken,
    ),
    false,
  );
});

test("same-token auth hydration is recognized as one session", () => {
  assert.equal(isSameAuthSessionToken("session-a", "session-a"), true);
  assert.equal(isSameAuthSessionToken("session-a", "session-b"), false);
  assert.equal(isSameAuthSessionToken("session-a", undefined), false);
});
