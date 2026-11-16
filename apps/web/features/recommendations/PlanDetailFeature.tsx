"use client";

import { useState } from "react";
import { PlanDetailScreen, PlanList } from "./PlanDetailScreen";
import {
  EmptyState,
  LoadingState,
  LocalDemoNotice,
  NoAccountState,
  RequestError,
} from "./RecommendationStates";
import { recommendationsService } from "./recommendationsService";
import { useRecommendationRequest } from "./useRecommendationRequest";

type PlanDetailFeatureProps = {
  accountId: string;
  token?: string | null;
};

export function PlanDetailFeature({ accountId, token }: PlanDetailFeatureProps) {
  const [selectedPlanId, setSelectedPlanId] = useState<string | null>(null);
  const plans = useRecommendationRequest(
    accountId ? () => recommendationsService.loadTradePlans(accountId, token) : null,
    `${accountId}:${token ?? ""}`,
  );
  const planList = plans.state.status === "success" ? plans.state.data : [];
  const selectedPlan =
    planList.find((plan) => plan.id === selectedPlanId) ?? planList[0] ?? null;
  const detail = useRecommendationRequest(
    selectedPlan
      ? () => recommendationsService.loadPlanDetail(accountId, selectedPlan, token)
      : null,
    `${accountId}:${token ?? ""}:${selectedPlan?.id ?? ""}`,
  );

  if (!accountId) {
    return <NoAccountState />;
  }

  return (
    <div className="stack">
      <LocalDemoNotice />
      {plans.state.status === "error" ? (
        <RequestError title="Could not load trade plans." message={plans.state.error} onRetry={plans.retry} />
      ) : plans.state.status !== "success" ? (
        <LoadingState label="Loading trade plans..." />
      ) : selectedPlan === null ? (
        <EmptyState label="No trade plans yet. A plan is created when a trade call returns a buy setup." />
      ) : (
        <>
          <PlanList plans={planList} selectedPlanId={selectedPlan.id} onSelect={setSelectedPlanId} />
          {detail.state.status === "error" ? (
            <RequestError
              title={`Could not load the ${selectedPlan.symbol} plan detail.`}
              message={detail.state.error}
              onRetry={detail.retry}
            />
          ) : detail.state.status !== "success" ||
            detail.state.data.tradeCall.runId !== selectedPlan.decisionRunId ? (
            <LoadingState label={`Loading the ${selectedPlan.symbol} plan...`} />
          ) : (
            <PlanDetailScreen plan={selectedPlan} detail={detail.state.data} />
          )}
        </>
      )}
    </div>
  );
}
