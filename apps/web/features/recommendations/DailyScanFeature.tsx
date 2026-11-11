"use client";

import { DailyScanScreen } from "./DailyScanScreen";
import {
  EmptyState,
  LoadingState,
  LocalDemoNotice,
  NoAccountState,
  RequestError,
} from "./RecommendationStates";
import { recommendationsService } from "./recommendationsService";
import { useRecommendationRequest } from "./useRecommendationRequest";

type DailyScanFeatureProps = {
  accountId: string;
  token?: string | null;
};

export function DailyScanFeature({ accountId, token }: DailyScanFeatureProps) {
  const { state, retry } = useRecommendationRequest(
    accountId ? () => recommendationsService.loadLatestScan(accountId, token) : null,
    `${accountId}:${token ?? ""}`,
  );

  if (!accountId) {
    return <NoAccountState />;
  }

  return (
    <div className="stack">
      <LocalDemoNotice />
      {state.status === "error" ? (
        <RequestError title="Could not load the daily scan." message={state.error} onRetry={retry} />
      ) : state.status !== "success" ? (
        <LoadingState label="Loading the latest daily scan..." />
      ) : state.data === null ? (
        <EmptyState label="No daily scan has run for this account yet." />
      ) : (
        <DailyScanScreen scan={state.data} />
      )}
    </div>
  );
}
