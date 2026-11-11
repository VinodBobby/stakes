import type {
  RepositionProposal,
  ScanRun,
  TradePlan,
  TradePlanEvent,
  TradePlanState,
} from "@stakes/contracts";
import { stakesApi } from "../../lib/api.ts";

export type RecommendationsApiClient = Pick<
  typeof stakesApi,
  | "scans"
  | "scan"
  | "tradePlans"
  | "tradePlan"
  | "tradePlanEvents"
  | "repositionProposals"
  | "repositionProposal"
>;

export function createRecommendationsService(
  apiClient: RecommendationsApiClient = stakesApi,
) {
  return {
    loadScans: (
      accountId: string,
      token?: string | null,
    ): Promise<ScanRun[]> => apiClient.scans(accountId, token),

    loadScan: (
      accountId: string,
      scanRunId: string,
      token?: string | null,
    ): Promise<ScanRun> => apiClient.scan(accountId, scanRunId, token),

    loadTradePlans: (
      accountId: string,
      params: { state?: TradePlanState; scanRunId?: string } = {},
      token?: string | null,
    ): Promise<TradePlan[]> => apiClient.tradePlans(accountId, params, token),

    loadTradePlan: (
      accountId: string,
      planId: string,
      token?: string | null,
    ): Promise<TradePlan> => apiClient.tradePlan(accountId, planId, token),

    loadTradePlanEvents: (
      accountId: string,
      planId: string,
      token?: string | null,
    ): Promise<TradePlanEvent[]> =>
      apiClient.tradePlanEvents(accountId, planId, token),

    loadRepositionProposals: (
      accountId: string,
      params: {
        connectedFinancialAccountId?: string;
        status?: "open" | "superseded" | "converted";
      } = {},
      token?: string | null,
    ): Promise<RepositionProposal[]> =>
      apiClient.repositionProposals(accountId, params, token),

    loadRepositionProposal: (
      accountId: string,
      proposalId: string,
      token?: string | null,
    ): Promise<RepositionProposal> =>
      apiClient.repositionProposal(accountId, proposalId, token),
  };
}

export const recommendationsService = createRecommendationsService();
