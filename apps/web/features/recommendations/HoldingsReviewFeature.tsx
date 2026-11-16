"use client";

import { HoldingsReviewScreen } from "./HoldingsReviewScreen";
import {
  EmptyState,
  LoadingState,
  LocalDemoNotice,
  NoAccountState,
  RequestError,
} from "./RecommendationStates";
import { recommendationsService } from "./recommendationsService";
import { useRecommendationRequest } from "./useRecommendationRequest";

type HoldingsReviewFeatureProps = {
  accountId: string;
  token?: string | null;
};

export function HoldingsReviewFeature({ accountId, token }: HoldingsReviewFeatureProps) {
  const { state, retry } = useRecommendationRequest(
    accountId
      ? () => recommendationsService.loadRepositionProposals(accountId, token)
      : null,
    `${accountId}:${token ?? ""}`,
  );

  if (!accountId) {
    return <NoAccountState />;
  }

  return (
    <div className="stack">
      <LocalDemoNotice />
      {state.status === "error" ? (
        <RequestError title="Could not load the holdings review." message={state.error} onRetry={retry} />
      ) : state.status !== "success" ? (
        <LoadingState label="Loading the holdings review..." />
      ) : state.data.length === 0 ? (
        <EmptyState label="No open holdings review proposals for this account." />
      ) : (
        <HoldingsReviewScreen
          proposals={state.data}
          createPaperPreview={(proposalId) =>
            recommendationsService.createProposalPaperPreview(accountId, proposalId, token)
          }
        />
      )}
    </div>
  );
}
