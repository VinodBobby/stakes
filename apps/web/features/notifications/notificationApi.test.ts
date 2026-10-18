import assert from "node:assert/strict";
import test from "node:test";

import {
  NotificationRequestError,
  subscribeToPublicList,
  updateMemberSubscriptions,
} from "./notificationApi.ts";
import { API_CONTRACT_VERSION } from "@stakes/contracts";

test("public subscription requests use the versioned public endpoint", async () => {
  const originalFetch = globalThis.fetch;
  let captured: { input: RequestInfo | URL; init?: RequestInit } | undefined;
  globalThis.fetch = async (input, init) => {
    captured = { input, init };
    return new Response(JSON.stringify({ status: "check_your_inbox" }), {
      status: 202,
      headers: {
        "Content-Type": "application/json",
        "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
      },
    });
  };

  try {
    await subscribeToPublicList({
      public_id: "weekly-notes",
      email: "reader@example.com",
      first_name: "Maya",
      country_code: "CA",
      consent_text_version: "2026-10",
      turnstile_token: "turnstile-token",
    });

    assert.ok(captured);
    assert.equal(
      String(captured.input),
      "http://127.0.0.1:8000/subscriptions/subscribe",
    );
    assert.equal(captured.init?.method, "POST");
    assert.equal(
      new Headers(captured.init?.headers).get("x-stakes-contract-version"),
      String(API_CONTRACT_VERSION),
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("member preferences use the authenticated update endpoint", async () => {
  const originalFetch = globalThis.fetch;
  let captured: { input: RequestInfo | URL; init?: RequestInit } | undefined;
  globalThis.fetch = async (input, init) => {
    captured = { input, init };
    return new Response(JSON.stringify([]), {
      status: 200,
      headers: {
        "Content-Type": "application/json",
        "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
      },
    });
  };

  try {
    await updateMemberSubscriptions(
      "account-1",
      [{ list_id: "list-1", subscribed: true }],
      "session-token",
    );

    assert.ok(captured);
    assert.equal(
      String(captured.input),
      "http://127.0.0.1:8000/me/subscriptions?platform_account_id=account-1",
    );
    assert.equal(captured.init?.method, "PUT");
    assert.equal(
      new Headers(captured.init?.headers).get("authorization"),
      "Bearer session-token",
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("notification requests reject a response without the contract version", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify({ status: "check_your_inbox" }), {
      status: 202,
      headers: { "Content-Type": "application/json" },
    });

  try {
    await assert.rejects(
      subscribeToPublicList({
        public_id: "weekly-notes",
        email: "reader@example.com",
        first_name: null,
        country_code: null,
        consent_text_version: "2026-10",
        turnstile_token: "turnstile-token",
      }),
      (error: unknown) => error instanceof NotificationRequestError,
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});
