import assert from "node:assert/strict";
import test from "node:test";

import { createScopedRequestCache } from "./scopedRequestCache.ts";

test("concurrent consumers share the same in-flight request", async () => {
  const cache = createScopedRequestCache<string[]>(15_000);
  let calls = 0;
  let finishRequest: ((value: string[]) => void) | undefined;
  const load = () => {
    calls += 1;
    return new Promise<string[]>((resolve) => {
      finishRequest = resolve;
    });
  };

  const first = cache.get("session-1:account-1", load);
  const second = cache.get("session-1:account-1", load);

  assert.strictEqual(first, second);
  assert.equal(calls, 0);
  await Promise.resolve();
  finishRequest?.(["result"]);
  assert.deepEqual(await first, ["result"]);
  assert.equal(calls, 1);
});

test("a remounted consumer reuses a fresh account-scoped result", async () => {
  const cache = createScopedRequestCache<string[]>(15_000);
  let calls = 0;
  const load = async () => {
    calls += 1;
    return ["backtest"];
  };

  assert.deepEqual(await cache.get("session-1:account-1", load), ["backtest"]);
  assert.deepEqual(await cache.get("session-1:account-1", load), ["backtest"]);
  assert.equal(calls, 1);
});

test("account and session changes use separate cache entries", async () => {
  const cache = createScopedRequestCache<string[]>(15_000);
  const calls: string[] = [];
  const load = (value: string) => async () => {
    calls.push(value);
    return [value];
  };

  assert.deepEqual(await cache.get("session-1:account-1", load("a1")), ["a1"]);
  assert.deepEqual(await cache.get("session-1:account-2", load("a2")), ["a2"]);
  assert.deepEqual(await cache.get("session-2:account-1", load("b1")), ["b1"]);
  assert.deepEqual(calls, ["a1", "a2", "b1"]);
});

test("invalidation starts a fresh request and ignores an older response", async () => {
  const cache = createScopedRequestCache<string[]>(15_000);
  let finishOldRequest: ((value: string[]) => void) | undefined;
  const oldRequest = cache.get(
    "session-1:account-1",
    () =>
      new Promise<string[]>((resolve) => {
        finishOldRequest = resolve;
      }),
  );

  cache.invalidate("session-1:account-1");
  const freshRequest = cache.get(
    "session-1:account-1",
    async () => ["fresh"],
    { refresh: true },
  );
  await Promise.resolve();
  finishOldRequest?.(["stale"]);

  assert.deepEqual(await oldRequest, ["stale"]);
  assert.deepEqual(await freshRequest, ["fresh"]);
  assert.deepEqual(
    await cache.get("session-1:account-1", async () => ["unexpected"]),
    ["fresh"],
  );
});

test("a failed request can be retried", async () => {
  const cache = createScopedRequestCache<string[]>(15_000);
  let calls = 0;

  await assert.rejects(
    cache.get("session-1:account-1", async () => {
      calls += 1;
      throw new Error("temporary failure");
    }),
    /temporary failure/,
  );
  assert.deepEqual(
    await cache.get("session-1:account-1", async () => {
      calls += 1;
      return ["recovered"];
    }),
    ["recovered"],
  );
  assert.equal(calls, 2);
});

test("a forced refresh bypasses a fresh result", async () => {
  let now = 0;
  const cache = createScopedRequestCache<string[]>(15_000, () => now);
  let calls = 0;
  const load = async () => [`result-${++calls}`];

  assert.deepEqual(await cache.get("session-1:account-1", load), ["result-1"]);
  assert.deepEqual(
    await cache.get("session-1:account-1", load, { refresh: true }),
    ["result-2"],
  );
  now = 15_001;
  assert.deepEqual(await cache.get("session-1:account-1", load), ["result-3"]);
  assert.equal(calls, 3);
});
