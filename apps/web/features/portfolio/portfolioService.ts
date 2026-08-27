import type {
  BrokerCredential,
  BrokerCredentialValidation,
  PortfolioSnapshot,
} from "@stakes/contracts";
import {
  stakesApi,
  type ConnectedAccountSummary,
} from "../../lib/api.ts";

export type PortfolioApiClient = Pick<
  typeof stakesApi,
  | "connectedAccounts"
  | "brokerCredentials"
  | "currentPortfolio"
  | "portfolioSnapshots"
  | "validateBrokerCredential"
  | "syncBrokerCredential"
>;

export function createPortfolioService(apiClient: PortfolioApiClient = stakesApi) {
  return {
    loadConnectedAccounts: async (
      accountId: string,
      token?: string | null,
    ): Promise<ConnectedAccountSummary[]> =>
      apiClient.connectedAccounts(accountId, token).catch(() => []),

    loadPortfolioResources: async (
      accountId: string,
      connectedFinancialAccountId: string | null,
      token?: string | null,
    ) => {
      const [brokerCredentials, currentPortfolio, snapshots] = await Promise.all([
        apiClient.brokerCredentials(accountId, token).catch(() => [] as BrokerCredential[]),
        apiClient.currentPortfolio(accountId, token, connectedFinancialAccountId),
        apiClient.portfolioSnapshots(accountId, token),
      ]);

      return { brokerCredentials, currentPortfolio, snapshots };
    },

    validateBrokerCredential: (
      accountId: string,
      brokerCredentialId: string,
      token?: string | null,
    ): Promise<BrokerCredentialValidation> =>
      apiClient.validateBrokerCredential(accountId, brokerCredentialId, token),

    syncBrokerCredential: (
      accountId: string,
      brokerCredentialId: string,
      token?: string | null,
    ): Promise<PortfolioSnapshot> =>
      apiClient.syncBrokerCredential(accountId, brokerCredentialId, token),
  };
}

export const portfolioService = createPortfolioService();
