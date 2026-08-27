import assert from "node:assert/strict";
import test from "node:test";
import {
  accountOnboardingVisibilityMessage,
  canCloseAccountOnboarding,
  failedAccountOnboardingValidation,
  idleAccountOnboardingValidation,
  networkAccountOnboardingValidationFailure,
  pendingAccountOnboardingValidation,
  safeAccountOnboardingError,
  successfulAccountOnboardingValidation,
} from "./accountOnboarding.ts";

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
});

test("visibility copy promises the setup state is preserved", () => {
  assert.match(accountOnboardingVisibilityMessage(), /stays open/);
});

test("credential material is redacted from save errors", () => {
  assert.equal(
    safeAccountOnboardingError(
      new Error("apiSecret=top-secret provider rejected"),
    ),
    "credential material provider rejected",
  );
});
