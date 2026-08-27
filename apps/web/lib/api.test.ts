import assert from "node:assert/strict";
import test from "node:test";

import { ApiRequestError, stakesApi } from "./api.ts";
import { API_CONTRACT_VERSION } from "@stakes/contracts";

const validMe = {
  user_id: "user-1",
  email: "user@example.com",
  profile_type: "admin",
  active_platform_account_id: null,
  accessible_platform_account_ids: ["account-1"],
};

const validPlatformAccount = {
  id: "account-1",
  name: "Paper account",
  status: "active",
  default_currency: "USD",
  created_at: "2026-08-26T00:00:00Z",
  allowed_asset_classes: ["equity"],
  feature_flags: [],
  risk_limits: {},
  member_count: 1,
  kill_switch: "inactive",
};

test("api responses are transformed and validated at the boundary", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify(validMe), {
      status: 200,
      headers: {
        "Content-Type": "application/json",
        "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
      },
    });

  try {
    assert.deepEqual(await stakesApi.me(), {
      userId: "user-1",
      email: "user@example.com",
      profileType: "admin",
      activePlatformAccountId: null,
      accessiblePlatformAccountIds: ["account-1"],
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api responses reject a missing contract version", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify(validMe), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });

  try {
    await assert.rejects(stakesApi.me(), (error: unknown) => {
      assert.ok(error instanceof ApiRequestError);
      assert.equal(error.code, "API_CONTRACT_VERSION_UNSUPPORTED");
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api responses reject a mismatched contract version", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify(validMe), {
      status: 200,
      headers: {
        "Content-Type": "application/json",
        "X-Stakes-Contract-Version": "999",
      },
    });

  try {
    await assert.rejects(stakesApi.me(), (error: unknown) => {
      assert.ok(error instanceof ApiRequestError);
      assert.equal(error.code, "API_CONTRACT_VERSION_UNSUPPORTED");
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("invalid api responses fail closed with a contract error", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({ ...validMe, unexpected_field: "not-in-contract" }),
      {
        status: 200,
        headers: {
          "Content-Type": "application/json",
          "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
        },
      },
    );

  try {
    await assert.rejects(stakesApi.me(), (error: unknown) => {
      assert.ok(error instanceof ApiRequestError);
      assert.equal(error.code, "API_CONTRACT_INVALID");
      assert.equal(error.category, "contract");
      assert.equal(error.retryable, false);
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("typed account responses reject unknown fields", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({ ...validPlatformAccount, unexpected_field: true }),
      {
        status: 200,
        headers: {
          "Content-Type": "application/json",
          "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
        },
      },
    );

  try {
    await assert.rejects(stakesApi.platformAccount("account-1"), (error: unknown) => {
      assert.ok(error instanceof ApiRequestError);
      assert.equal(error.code, "API_CONTRACT_INVALID");
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});
