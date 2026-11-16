import type { BrokerCredentialValidation } from "@stakes/contracts";

export type AccountOnboardingStatus = "idle" | "pending" | "success" | "error";

export type AccountOnboardingValidationState = {
  status: AccountOnboardingStatus;
  message?: string;
};

export const idleAccountOnboardingValidation: AccountOnboardingValidationState =
  {
    status: "idle",
  };

export function pendingAccountOnboardingValidation(): AccountOnboardingValidationState {
  return { status: "pending" };
}

export function successfulAccountOnboardingValidation(
  accountLabel: string,
): AccountOnboardingValidationState {
  return {
    status: "success",
    message: `${accountLabel} was validated. You can now close this setup flow and sync balances from the saved routes table.`,
  };
}

export function syncedAccountOnboardingValidation(
  accountLabel: string,
  balances: { totalEquity: string; cashBalance: string },
): AccountOnboardingValidationState {
  return {
    status: "success",
    message: `${accountLabel} was validated and balances were synced: ${balances.totalEquity} equity, ${balances.cashBalance} cash.`,
  };
}

export function unsyncedAccountOnboardingValidation(
  accountLabel: string,
  error: unknown,
): AccountOnboardingValidationState {
  return {
    status: "success",
    message: `${accountLabel} was validated, but the balance sync failed: ${safeBrokerSyncError(error)} Use Sync in the saved routes table to retry.`,
  };
}

export function failedAccountOnboardingValidation(
  message: string,
): AccountOnboardingValidationState {
  return { status: "error", message };
}

export function networkAccountOnboardingValidationFailure(): AccountOnboardingValidationState {
  return failedAccountOnboardingValidation(
    "Unable to reach the validation service. Your saved route is still recoverable. Check your connection and retry validation.",
  );
}

export function isNetworkAccountOnboardingError(error: unknown): boolean {
  if (error instanceof TypeError) {
    return true;
  }
  const message = error instanceof Error ? error.message : "";
  return /failed to fetch|network error|network request|load failed/i.test(
    message,
  );
}

export function canCloseAccountOnboarding(
  state: AccountOnboardingValidationState,
): boolean {
  return state.status === "success";
}

export function canRestartAccountOnboarding(
  hasSavedCredential: boolean,
  state: AccountOnboardingValidationState,
): boolean {
  return !hasSavedCredential || canCloseAccountOnboarding(state);
}

export function accountOnboardingVisibilityMessage(): string {
  return "This setup stays open while you switch tabs. Return to continue when you are ready.";
}

export function accountOnboardingVisibilityState(
  visibilityState: DocumentVisibilityState,
): "hidden" | "visible" {
  return visibilityState === "hidden" ? "hidden" : "visible";
}

// A sync failure must not reuse the validation copy; the route is already
// validated and only the balance pull failed.
export function safeBrokerSyncError(error: unknown): string {
  if (isNetworkAccountOnboardingError(error)) {
    return "The Stakes API did not return a readable response while syncing balances.";
  }
  return safeAccountOnboardingError(error);
}

export function safeAccountOnboardingError(error: unknown): string {
  if (isNetworkAccountOnboardingError(error)) {
    return networkAccountOnboardingValidationFailure().message ?? "";
  }
  const message = error instanceof Error ? error.message : "";
  if (!message) {
    return "Unable to save this route. Check the provider details and retry.";
  }

  return message
    .replace(
      /(?:api[_ -]?key|api[_ -]?secret|private key|access token|refresh token|token|secret)\s*[:=]\s*[^,;\s]+/gi,
      "credential material",
    )
    .slice(0, 300);
}

export function accountOnboardingValidationFailure(
  error: unknown,
): AccountOnboardingValidationState {
  return isNetworkAccountOnboardingError(error)
    ? networkAccountOnboardingValidationFailure()
    : failedAccountOnboardingValidation(safeAccountOnboardingError(error));
}

export async function validateAccountOnboardingRoute(
  accountLabel: string,
  validate: () => Promise<BrokerCredentialValidation | null>,
  describeFailure: (validation: BrokerCredentialValidation) => string,
): Promise<AccountOnboardingValidationState> {
  try {
    const validation = await validate();
    if (!validation) {
      return failedAccountOnboardingValidation(
        "The active account changed before validation finished. Reopen the saved route and retry.",
      );
    }
    if (validation.outcome !== "validated") {
      return failedAccountOnboardingValidation(
        `Validation failed. ${describeFailure(validation)}`,
      );
    }
    return successfulAccountOnboardingValidation(accountLabel);
  } catch (error) {
    return accountOnboardingValidationFailure(error);
  }
}
