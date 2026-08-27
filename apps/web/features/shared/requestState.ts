export type RequestState<T> =
  | { status: "idle" }
  | { status: "pending"; requestId: number }
  | { status: "success"; data: T; completedAt: string }
  | { status: "error"; error: string; completedAt: string };

export const idleRequestState = <T>(): RequestState<T> => ({
  status: "idle",
});

export const pendingRequestState = <T>(requestId: number): RequestState<T> => ({
  status: "pending",
  requestId,
});

export const isRequestPending = <T>(state: RequestState<T>) =>
  state.status === "pending";

export const isCurrentPendingRequest = <T>(
  state: RequestState<T> | undefined,
  requestId: number,
) => state?.status === "pending" && state.requestId === requestId;

export const requestStateMapHasPending = <T>(
  states: Readonly<Record<string, RequestState<T>>>,
  key: string,
) => isRequestPending(states[key] ?? idleRequestState<T>());
