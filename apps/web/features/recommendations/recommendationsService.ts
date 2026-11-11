import type {
  RepositionPaperPreview,
  RepositionProposal,
  ScanRun,
  TradeCall,
  TradePlan,
  TradePlanEvent,
} from "@stakes/contracts";
import { stakesApi } from "../../lib/api.ts";

export type RecommendationsApiClient = Pick<
  typeof stakesApi,
  | "scans"
  | "tradePlans"
  | "tradePlanEvents"
  | "tradeCall"
  | "repositionProposals"
  | "repositionProposalPaperPreview"
>;

export type PlanDetail = {
  events: TradePlanEvent[];
  tradeCall: TradeCall;
};

export function createRecommendationsService(
  apiClient: RecommendationsApiClient = stakesApi,
) {
  return {
    /** Newest scan run for the account, or null when none has run. */
    loadLatestScan: async (
      accountId: string,
      token?: string | null,
    ): Promise<ScanRun | null> =>
      (await apiClient.scans(accountId, token))[0] ?? null,

    loadTradePlans: (
      accountId: string,
      token?: string | null,
    ): Promise<TradePlan[]> => apiClient.tradePlans(accountId, {}, token),

    /** State history plus the decision run that carries labels, roles, and sources. */
    loadPlanDetail: async (
      accountId: string,
      plan: TradePlan,
      token?: string | null,
    ): Promise<PlanDetail> => {
      const [events, tradeCall] = await Promise.all([
        apiClient.tradePlanEvents(accountId, plan.id, token),
        apiClient.tradeCall(accountId, plan.decisionRunId, token),
      ]);
      return { events, tradeCall };
    },

    loadRepositionProposals: (
      accountId: string,
      token?: string | null,
    ): Promise<RepositionProposal[]> =>
      apiClient.repositionProposals(accountId, { status: "open" }, token),

    /** Builds a paper preview only; approval and submission stay in the order flow. */
    createProposalPaperPreview: (
      accountId: string,
      proposalId: string,
      token?: string | null,
    ): Promise<RepositionPaperPreview> =>
      apiClient.repositionProposalPaperPreview(accountId, proposalId, token),
  };
}

export type RecommendationsService = ReturnType<
  typeof createRecommendationsService
>;

export const recommendationsService = createRecommendationsService();
