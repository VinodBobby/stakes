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

export function canCloseAccountOnboarding(
  state: AccountOnboardingValidationState,
): boolean {
  return state.status === "success";
}

export function accountOnboardingVisibilityMessage(): string {
  return "This setup stays open while you switch tabs. Return to continue when you are ready.";
}

export function safeAccountOnboardingError(error: unknown): string {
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
