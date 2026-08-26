import assert from "node:assert/strict";
import test from "node:test";

import {
  invalidateActiveAccountSwitches,
  isCurrentAuthSessionGeneration,
  isSameAuthSessionToken,
  isResolvedActiveAccountContext,
  createAuthSessionHydrationCoordinator,
  mayStartAuthSessionHydration,
  resolveActiveAccountId,
  shouldHydrateAuthSessionEvent,
  shouldEndAuthSessionRestore,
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

test("same-token auth hydration shares one promise", async () => {
  const coordinator = createAuthSessionHydrationCoordinator<string>();
  let calls = 0;
  const hydrate = async (token: string | null) => {
    calls += 1;
    await Promise.resolve();
    return token ?? "missing";
  };

  const first = coordinator.run("session-a", hydrate);
  const second = coordinator.run("session-a", hydrate);

  assert.strictEqual(first, second);
  assert.equal(coordinator.hasInFlight(), true);
  assert.equal(await second, "session-a");
  assert.equal(calls, 1);
  assert.equal(coordinator.hasInFlight(), false);
});

test("a new token supersedes hydration and sign-out resets it", async () => {
  const coordinator = createAuthSessionHydrationCoordinator<string>();
  let calls = 0;
  let releaseFirst: (() => void) | undefined;
  const hydrate = async (token: string | null) => {
    calls += 1;
    if (token === "session-a" && calls === 1) {
      await new Promise<void>((resolve) => {
        releaseFirst = resolve;
      });
    }
    return token ?? "signed-out";
  };

  const first = coordinator.run("session-a", hydrate);
  await Promise.resolve();
  assert.equal(coordinator.hasInFlight(), true);
  const second = coordinator.run("session-b", hydrate);
  assert.notStrictEqual(first, second);
  assert.equal(await second, "session-b");
  releaseFirst?.();
  assert.equal(await first, "session-a");
  assert.equal(calls, 2);
});

test("reset clears pending hydration before a same-token retry", async () => {
  const coordinator = createAuthSessionHydrationCoordinator<string>();
  let calls = 0;
  let releaseFirst: (() => void) | undefined;
  const hydrate = async (token: string | null) => {
    calls += 1;
    if (calls === 1) {
      await new Promise<void>((resolve) => {
        releaseFirst = resolve;
      });
    }
    return token ?? "signed-out";
  };

  const first = coordinator.run("session-a", hydrate);
  await Promise.resolve();
  assert.equal(coordinator.hasInFlight(), true);

  coordinator.reset();
  assert.equal(coordinator.hasInFlight(), false);
  const afterSignOut = coordinator.run("session-a", hydrate);
  assert.notStrictEqual(first, afterSignOut);
  releaseFirst?.();
  assert.equal(await first, "session-a");
  assert.equal(await afterSignOut, "session-a");
  assert.equal(calls, 2);
  assert.equal(isSameAuthSessionToken("session-a", undefined), false);
});

test("token refresh restarts hydration only when one is pending", async () => {
  const coordinator = createAuthSessionHydrationCoordinator<string>();
  const pending = coordinator.run("session-a", async () => "session-a");
  assert.equal(
    shouldHydrateAuthSessionEvent("TOKEN_REFRESHED", coordinator.hasInFlight()),
    true,
  );
  await pending;
  assert.equal(
    shouldHydrateAuthSessionEvent("TOKEN_REFRESHED", coordinator.hasInFlight()),
    false,
  );
  assert.equal(shouldHydrateAuthSessionEvent("SIGNED_IN", false), true);
});

test("only the current refreshed token may finish session restore", () => {
  assert.equal(shouldEndAuthSessionRestore("session-b", "session-b"), true);
  assert.equal(shouldEndAuthSessionRestore("session-a", "session-b"), false);
});
