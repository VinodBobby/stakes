"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  idleRequestState,
  pendingRequestState,
  type RequestState,
} from "../shared/requestState";
import { requestErrorMessage } from "./recommendationPresentation";

/**
 * Runs `load` whenever `key` changes or `retry` is called. A null `load`
 * leaves the request idle (for example, before an account is selected).
 */
export function useRecommendationRequest<T>(
  load: (() => Promise<T>) | null,
  key: string,
) {
  const [state, setState] = useState<RequestState<T>>(idleRequestState<T>());
  const [attempt, setAttempt] = useState(0);
  const loadRef = useRef(load);
  loadRef.current = load;
  const enabled = load !== null;

  useEffect(() => {
    const run = loadRef.current;
    if (!run) {
      setState(idleRequestState<T>());
      return;
    }
    let cancelled = false;
    setState(pendingRequestState<T>(attempt));
    run().then(
      (data) => {
        if (!cancelled) {
          setState({ status: "success", data, completedAt: new Date().toISOString() });
        }
      },
      (error: unknown) => {
        if (!cancelled) {
          setState({
            status: "error",
            error: requestErrorMessage(error),
            completedAt: new Date().toISOString(),
          });
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [key, attempt, enabled]);

  const retry = useCallback(() => setAttempt((value) => value + 1), []);
  return { state, retry };
}
