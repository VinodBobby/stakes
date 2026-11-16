import assert from "node:assert/strict";
import test from "node:test";
import type { BrokerCredentialValidation } from "@stakes/contracts";
import {
  accountOnboardingVisibilityMessage,
  accountOnboardingVisibilityState,
  accountOnboardingValidationFailure,
  canCloseAccountOnboarding,
  canRestartAccountOnboarding,
  failedAccountOnboardingValidation,
  idleAccountOnboardingValidation,
  networkAccountOnboardingValidationFailure,
  pendingAccountOnboardingValidation,
  safeAccountOnboardingError,
  successfulAccountOnboardingValidation,
  syncedAccountOnboardingValidation,
  unsyncedAccountOnboardingValidation,
  validateAccountOnboardingRoute,
} from "./accountOnboarding.ts";

const validatedRoute: BrokerCredentialValidation = {
  id: "33333333-3333-3333-3333-333333333333",
  platformAccountId: "account-id",
  connectedBrokerAccountId: "22222222-2222-2222-2222-222222222222",
  brokerCredentialId: "11111111-1111-1111-1111-111111111111",
  provider: "alpaca" as const,
  environment: "paper" as const,
  outcome: "validated" as const,
  providerAccountId: "alpaca-account-id",
  providerStatus: "ACTIVE",
  providerStatusCode: null,
  errorCategory: null,
  requestMetadata: {
    provider: "ALPACA" as const,
    providerEnvironment: "paper" as const,
    requestId: "request-id",
    endpoint: "/v2/account",
    requestedAt: "2026-05-27T04:00:00.000Z",
    rawPayloadStored: false as const,
    source: "provider" as const,
  },
  createdAt: "2026-05-27T04:00:01.000Z",
};

test("account onboarding keeps the flow open until validation succeeds", () => {
  assert.equal(
    canCloseAccountOnboarding(idleAccountOnboardingValidation),
    false,
  );
  assert.equal(
    canCloseAccountOnboarding(pendingAccountOnboardingValidation()),
    false,
  );
  assert.equal(
    canCloseAccountOnboarding(
      failedAccountOnboardingValidation("provider rejected"),
    ),
    false,
  );
  assert.equal(
    canCloseAccountOnboarding(
      successfulAccountOnboardingValidation("Alpaca Paper"),
    ),
    true,
  );
});

test("validated routes report the synced balances or the sync failure", () => {
  const synced = syncedAccountOnboardingValidation("Alpaca Paper", {
    totalEquity: "$100,000",
    cashBalance: "$100,000",
  });
  assert.equal(canCloseAccountOnboarding(synced), true);
  assert.match(synced.message ?? "", /\$100,000 equity, \$100,000 cash/);

  const unsynced = unsyncedAccountOnboardingValidation(
    "Alpaca Paper",
    new Error("BROKER_CREDENTIAL_SYNC_NOT_SUPPORTED"),
  );
  assert.equal(canCloseAccountOnboarding(unsynced), true);
  assert.match(unsynced.message ?? "", /BROKER_CREDENTIAL_SYNC_NOT_SUPPORTED/);
  assert.match(unsynced.message ?? "", /Sync in the saved routes table/);
});

test("provider and network failures remain retryable", () => {
  assert.deepEqual(
    failedAccountOnboardingValidation("Provider rejected the credentials"),
    { status: "error", message: "Provider rejected the credentials" },
  );
  assert.match(
    networkAccountOnboardingValidationFailure().message ?? "",
    /retry validation/,
  );
  assert.equal(
    canCloseAccountOnboarding(
      successfulAccountOnboardingValidation("Alpaca Paper"),
    ),
    true,
  );
  assert.equal(
    canRestartAccountOnboarding(
      true,
      failedAccountOnboardingValidation("Provider rejected"),
    ),
    false,
  );
  assert.equal(
    canRestartAccountOnboarding(
      true,
      successfulAccountOnboardingValidation("Alpaca Paper"),
    ),
    true,
  );
});

test("visibility copy promises the setup state is preserved", () => {
  assert.match(accountOnboardingVisibilityMessage(), /stays open/);
  assert.equal(accountOnboardingVisibilityState("hidden"), "hidden");
  assert.equal(accountOnboardingVisibilityState("visible"), "visible");
});

test("credential material is redacted from save errors", () => {
  assert.equal(
    safeAccountOnboardingError(
      new Error("apiSecret=top-secret provider rejected"),
    ),
    "credential material provider rejected",
  );
});

test("network failures use recoverable validation guidance", () => {
  const networkError = new TypeError("Failed to fetch");

  assert.deepEqual(accountOnboardingValidationFailure(networkError), {
    status: "error",
    message:
      "Unable to reach the validation service. Your saved route is still recoverable. Check your connection and retry validation.",
  });
  assert.match(safeAccountOnboardingError(networkError), /saved route is still recoverable/);
});

test("route validation exercises callback outcomes and supports retry", async () => {
  let attempts = 0;
  const result = await validateAccountOnboardingRoute(
    "Alpaca Paper",
    async () => {
      attempts += 1;
      return attempts === 1
        ? {
            ...validatedRoute,
            outcome: "failed",
            errorCategory: "invalid_credentials",
          }
        : validatedRoute;
    },
    () => "The provider rejected the credentials. Retry validation.",
  );

  assert.deepEqual(result, {
    status: "error",
    message:
      "Validation failed. The provider rejected the credentials. Retry validation.",
  });

  const retry = await validateAccountOnboardingRoute(
    "Alpaca Paper",
    async () => {
      attempts += 1;
      return validatedRoute;
    },
    () => "unused",
  );
  assert.equal(retry.status, "success");
  assert.equal(attempts, 2);
});
