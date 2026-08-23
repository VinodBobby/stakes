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
