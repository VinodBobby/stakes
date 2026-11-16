export function resolveActiveAccountId(
  effectiveAccountId: string | null,
): string | null {
  return effectiveAccountId;
}

export function isResolvedActiveAccountContext(
  effectiveAccountId: string | null,
  loadedAccountId: string | null,
  isLoading: boolean,
): boolean {
  return (
    !isLoading &&
    effectiveAccountId !== null &&
    effectiveAccountId === loadedAccountId
  );
}

export function shouldApplyActiveAccountSwitchResponse(
  requestId: number,
  latestRequestId: number,
): boolean {
  return requestId === latestRequestId;
}

export function invalidateActiveAccountSwitches(currentRequestId: number): number {
  return currentRequestId + 1;
}

export function isCurrentAuthSessionGeneration(
  sessionGeneration: number,
  currentSessionGeneration: number,
): boolean {
  return sessionGeneration === currentSessionGeneration;
}

export function isSameAuthSessionToken(
  candidateSessionToken: string | null,
  inFlightSessionToken: string | null | undefined,
): boolean {
  return (
    inFlightSessionToken !== undefined &&
    candidateSessionToken === inFlightSessionToken
  );
}

export function shouldHydrateAuthSessionEvent(
  event: string,
  hasInFlightHydration: boolean,
  isHydratedAuthUser = false,
): boolean {
  if (hasInFlightHydration) {
    return event === "SIGNED_IN" || event === "TOKEN_REFRESHED";
  }
  return event === "SIGNED_IN" && !isHydratedAuthUser;
}

// Supabase re-emits SIGNED_IN for the existing session whenever the tab
// becomes visible again; that must not be treated as a fresh sign-in.
export function isHydratedAuthUser(
  candidateAuthUserId: string | null | undefined,
  hydratedAuthUserId: string | null,
): boolean {
  return (
    hydratedAuthUserId !== null && candidateAuthUserId === hydratedAuthUserId
  );
}

// A failed background refresh of the account already on screen keeps the
// loaded data; clearing it would unmount open screens, overlays, and forms.
export function shouldKeepLoadedAccountOnRefreshFailure(
  requestedAccountId: string,
  loadedAccountId: string | null,
): boolean {
  return loadedAccountId !== null && requestedAccountId === loadedAccountId;
}

export function shouldEndAuthSessionRestore(
  expectedSessionToken: string,
  currentSessionToken: string | null,
): boolean {
  return expectedSessionToken === currentSessionToken;
}

export type AuthSessionHydrationCoordinator<T> = {
  run(
    sessionToken: string | null,
    hydrate: (sessionToken: string | null) => Promise<T>,
  ): Promise<T>;
  hasInFlight(): boolean;
  reset(): void;
};

export function createAuthSessionHydrationCoordinator<T>(): AuthSessionHydrationCoordinator<T> {
  let inFlight:
    | { sessionToken: string | null; promise: Promise<T> }
    | undefined;

  return {
    run(sessionToken, hydrate) {
      if (
        inFlight &&
        isSameAuthSessionToken(sessionToken, inFlight.sessionToken)
      ) {
        return inFlight.promise;
      }

      const promise = Promise.resolve().then(() => hydrate(sessionToken));
      inFlight = { sessionToken, promise };
      const clear = () => {
        if (inFlight?.promise === promise) {
          inFlight = undefined;
        }
      };
      promise.then(clear, clear);
      return promise;
    },
    hasInFlight() {
      return inFlight !== undefined;
    },
    reset() {
      inFlight = undefined;
    },
  };
}

export function mayStartAuthSessionHydration(
  candidateSessionToken: string | null,
  currentSessionToken: string | null,
): boolean {
  return (
    currentSessionToken === null || candidateSessionToken === currentSessionToken
  );
}
