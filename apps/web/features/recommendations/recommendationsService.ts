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
    loadScans: async (
      accountId: string,
      token?: string | null,
    ): Promise<ScanRun[]> => apiClient.scans(accountId, token).catch(() => []),

    loadScan: async (
      accountId: string,
      scanRunId: string,
      token?: string | null,
    ): Promise<ScanRun | null> =>
      apiClient.scan(accountId, scanRunId, token).catch(() => null),

    loadTradePlans: async (
      accountId: string,
      params: { state?: TradePlanState; scanRunId?: string } = {},
      token?: string | null,
    ): Promise<TradePlan[]> =>
      apiClient.tradePlans(accountId, params, token).catch(() => []),

    loadTradePlan: async (
      accountId: string,
      planId: string,
      token?: string | null,
    ): Promise<TradePlan | null> =>
      apiClient.tradePlan(accountId, planId, token).catch(() => null),

    loadTradePlanEvents: async (
      accountId: string,
      planId: string,
      token?: string | null,
    ): Promise<TradePlanEvent[]> =>
      apiClient.tradePlanEvents(accountId, planId, token).catch(() => []),

    loadRepositionProposals: async (
      accountId: string,
      params: {
        connectedFinancialAccountId?: string;
        status?: "open" | "superseded" | "converted";
      } = {},
      token?: string | null,
    ): Promise<RepositionProposal[]> =>
      apiClient.repositionProposals(accountId, params, token).catch(() => []),

    loadRepositionProposal: async (
      accountId: string,
      proposalId: string,
      token?: string | null,
    ): Promise<RepositionProposal | null> =>
      apiClient.repositionProposal(accountId, proposalId, token).catch(() => null),
  };
}

export const recommendationsService = createRecommendationsService();
