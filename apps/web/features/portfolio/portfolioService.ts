import type {
  BrokerCredential,
  BrokerCredentialValidation,
  PortfolioSnapshot,
  ProfileType,
  UpdateBrokerCredentialRequest,
} from "@stakes/contracts";
import {
  ApiRequestError,
  stakesApi,
  type ConnectedAccountSummary,
} from "../../lib/api.ts";

export type PortfolioApiClient = Pick<
  typeof stakesApi,
  | "connectedAccounts"
  | "brokerCredentials"
  | "currentPortfolio"
  | "portfolioSnapshots"
  | "portfolioSnapshotHistory"
  | "validateBrokerCredential"
  | "syncBrokerCredential"
  | "updateBrokerCredential"
  | "removeBrokerCredential"
>;

export function canManageBrokerCredentialLifecycle(
  profileType: ProfileType,
): boolean {
  return profileType === "admin";
}

export function getBrokerCredentialEditorKey(credentialId: string): string {
  return `broker-credential-editor-${credentialId}`;
}

function isPortfolioNotFoundError(error: unknown): boolean {
  return (
    error instanceof ApiRequestError &&
    error.code === "CONNECTED_ACCOUNT_NOT_FOUND"
  );
}

function isEligibleDefault(credential: BrokerCredential): boolean {
  return (
    credential.status === "pending_validation" || credential.status === "active"
  );
}

function isSameBrokerRoute(
  left: BrokerCredential,
  right: BrokerCredential,
): boolean {
  return (
    left.provider === right.provider && left.environment === right.environment
  );
}

export function reconcileBrokerCredentialUpdate(
  credentials: BrokerCredential[],
  previous: BrokerCredential,
  updated: BrokerCredential,
): BrokerCredential[] {
  const next = credentials.map((credential) =>
    credential.id === updated.id ? updated : credential,
  );
  if (!isSameBrokerRoute(previous, updated)) {
    return next;
  }

  if (updated.isDefault && isEligibleDefault(updated)) {
    return next.map((credential) =>
      isSameBrokerRoute(credential, updated)
        ? { ...credential, isDefault: credential.id === updated.id }
        : credential,
    );
  }

  if (previous.isDefault && !updated.isDefault) {
    const replacement = next.find(
      (credential) =>
        credential.id !== updated.id &&
        isSameBrokerRoute(credential, updated) &&
        isEligibleDefault(credential),
    );
    return next.map((credential) =>
      isSameBrokerRoute(credential, updated)
        ? { ...credential, isDefault: credential.id === replacement?.id }
        : credential,
    );
  }

  return next;
}

export function reconcileBrokerCredentialRemoval(
  credentials: BrokerCredential[],
  removed: BrokerCredential,
  wasDefault = removed.isDefault,
): BrokerCredential[] {
  const remaining = credentials.filter((credential) => credential.id !== removed.id);
  if (!wasDefault) {
    return remaining;
  }
  const replacement = remaining.find(
    (credential) =>
      isSameBrokerRoute(credential, removed) && isEligibleDefault(credential),
  );
  return remaining.map((credential) =>
    isSameBrokerRoute(credential, removed)
      ? { ...credential, isDefault: credential.id === replacement?.id }
      : credential,
  );
}

export function clearRemovedBrokerCredentialEditor(
  editingCredential: BrokerCredential | null,
  removedCredential: BrokerCredential,
): BrokerCredential | null {
  return editingCredential?.id === removedCredential.id
    ? null
    : editingCredential;
}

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
      connectedFinancialAccountIds: string[] = [],
    ) => {
      const snapshotHistoryRequest = Promise.all(
        connectedFinancialAccountIds.map((historyAccountId) =>
          apiClient.portfolioSnapshotHistory(
            accountId,
            { connectedFinancialAccountId: historyAccountId, limit: 500 },
            token,
          ),
        ),
      )
        .then((pages) => pages.flatMap((page) => page.items))
        .catch(() => [] as PortfolioSnapshot[]);

      const [
        brokerCredentials,
        currentPortfolio,
        snapshots,
        snapshotHistory,
      ] = await Promise.all([
        apiClient.brokerCredentials(accountId, token).catch(() => [] as BrokerCredential[]),
        apiClient
          .currentPortfolio(accountId, token, connectedFinancialAccountId)
          .catch((error: unknown): PortfolioSnapshot | undefined => {
            // A new account has no portfolio until a broker route is synced.
            if (isPortfolioNotFoundError(error)) {
              return undefined;
            }
            throw error;
          }),
        apiClient.portfolioSnapshots(accountId, token),
        snapshotHistoryRequest,
      ]);

      return { brokerCredentials, currentPortfolio, snapshots, snapshotHistory };
    },

    refreshBrokerCredentials: (
      accountId: string,
      token?: string | null,
    ): Promise<BrokerCredential[]> =>
      apiClient.brokerCredentials(accountId, token),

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

    updateBrokerCredential: (
      accountId: string,
      brokerCredentialId: string,
      body: UpdateBrokerCredentialRequest,
      token?: string | null,
    ): Promise<BrokerCredential> =>
      apiClient.updateBrokerCredential(
        accountId,
        brokerCredentialId,
        body,
        token,
      ),

    removeBrokerCredential: (
      accountId: string,
      brokerCredentialId: string,
      token?: string | null,
    ): Promise<BrokerCredential> =>
      apiClient.removeBrokerCredential(accountId, brokerCredentialId, token),
  };
}

export const portfolioService = createPortfolioService();
