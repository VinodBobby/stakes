import assert from "node:assert/strict";
import test from "node:test";
import type { BrokerCredential } from "@stakes/contracts";

import { ApiRequestError } from "../../lib/api.ts";
import {
  canManageBrokerCredentialLifecycle,
  clearRemovedBrokerCredentialEditor,
  createPortfolioService,
  getBrokerCredentialEditorKey,
  reconcileBrokerCredentialRemoval,
  reconcileBrokerCredentialUpdate,
  type PortfolioApiClient,
} from "./portfolioService.ts";

test("broker credential lifecycle controls follow the profile role", () => {
  assert.equal(canManageBrokerCredentialLifecycle("admin"), true);
  assert.equal(canManageBrokerCredentialLifecycle("regular_user"), false);
});

test("broker credential editors reset when the saved route changes", () => {
  assert.notEqual(
    getBrokerCredentialEditorKey("credential-1"),
    getBrokerCredentialEditorKey("credential-2"),
  );
});

const snapshot = {
  id: "snapshot-1",
} as never;

test("portfolio service loads account resources behind one feature boundary", async () => {
  const calls: string[] = [];
  const apiClient: PortfolioApiClient = {
    connectedAccounts: async () => {
      calls.push("connectedAccounts");
      return [{ id: "connected-1" }] as never;
    },
    brokerCredentials: async () => {
      calls.push("brokerCredentials");
      return [];
    },
    currentPortfolio: async (_accountId, _token, connectedAccountId) => {
      calls.push(`currentPortfolio:${connectedAccountId}`);
      return snapshot;
    },
    portfolioSnapshots: async () => {
      calls.push("portfolioSnapshots");
      return [snapshot];
    },
    portfolioSnapshotHistory: async (_accountId, params) => {
      calls.push(
        `portfolioSnapshotHistory:${params?.connectedFinancialAccountId}`,
      );
      return { items: [snapshot], nextCursor: null, hasMore: false } as never;
    },
    validateBrokerCredential: async () => {
      calls.push("validateBrokerCredential");
      return {} as never;
    },
    syncBrokerCredential: async () => {
      calls.push("syncBrokerCredential");
      return snapshot;
    },
    updateBrokerCredential: async () => ({}) as never,
    removeBrokerCredential: async () => ({}) as never,
  };
  const service = createPortfolioService(apiClient);

  const connectedAccounts = await service.loadConnectedAccounts("account-1");
  const resources = await service.loadPortfolioResources(
    "account-1",
    connectedAccounts[0]?.id ?? null,
    undefined,
    [connectedAccounts[0].id],
  );

  assert.deepEqual(connectedAccounts, [{ id: "connected-1" }]);
  assert.equal(resources.currentPortfolio, snapshot);
  assert.deepEqual(resources.snapshots, [snapshot]);
  assert.deepEqual(resources.snapshotHistory, [snapshot]);
  assert.deepEqual(calls, [
    "connectedAccounts",
    "portfolioSnapshotHistory:connected-1",
    "brokerCredentials",
    "currentPortfolio:connected-1",
    "portfolioSnapshots",
  ]);
});

test("a new account without a portfolio still loads its resources", async () => {
  const notFound = (code: string) =>
    new ApiRequestError({
      code,
      category: "tenancy",
      message: code,
      retryable: false,
    });
  const apiClient = (currentPortfolioError: Error): PortfolioApiClient => ({
    connectedAccounts: async () => [],
    brokerCredentials: async () => [],
    currentPortfolio: async () => {
      throw currentPortfolioError;
    },
    portfolioSnapshots: async () => [],
    portfolioSnapshotHistory: async () => ({
      items: [],
      nextCursor: null,
      hasMore: false,
    }),
    validateBrokerCredential: async () => ({}) as never,
    syncBrokerCredential: async () => snapshot,
    updateBrokerCredential: async () => ({}) as never,
    removeBrokerCredential: async () => ({}) as never,
  });

  const resources = await createPortfolioService(
    apiClient(notFound("CONNECTED_ACCOUNT_NOT_FOUND")),
  ).loadPortfolioResources("account-1", null);
  assert.equal(resources.currentPortfolio, undefined);
  assert.deepEqual(resources.snapshots, []);

  await assert.rejects(
    createPortfolioService(
      apiClient(notFound("PLATFORM_ACCOUNT_NOT_ALLOWED")),
    ).loadPortfolioResources("account-1", null),
  );
});

test("portfolio service keeps broker mutations typed and feature-scoped", async () => {
  const calls: string[] = [];
  const apiClient: PortfolioApiClient = {
    connectedAccounts: async () => [],
    brokerCredentials: async () => [],
    currentPortfolio: async () => snapshot,
    portfolioSnapshots: async () => [],
    portfolioSnapshotHistory: async () => ({
      items: [],
      nextCursor: null,
      hasMore: false,
    }),
    validateBrokerCredential: async (accountId, credentialId, token) => {
      calls.push(`${accountId}:${credentialId}:${token}`);
      return { outcome: "validated" } as never;
    },
    syncBrokerCredential: async (accountId, credentialId) => {
      calls.push(`${accountId}:${credentialId}:sync`);
      return snapshot;
    },
    updateBrokerCredential: async () => ({}) as never,
    removeBrokerCredential: async () => ({}) as never,
  };
  const service = createPortfolioService(apiClient);

  const validation = await service.validateBrokerCredential(
    "account-1",
    "credential-1",
    "token",
  );
  const synced = await service.syncBrokerCredential(
    "account-1",
    "credential-1",
    "token",
  );

  assert.equal(validation.outcome, "validated");
  assert.equal(synced, snapshot);
  assert.deepEqual(calls, [
    "account-1:credential-1:token",
    "account-1:credential-1:sync",
  ]);
});

test("portfolio service refreshes broker credentials after a mutation", async () => {
  const credentials = [{ id: "credential-1", isDefault: true }] as never;
  const apiClient: PortfolioApiClient = {
    connectedAccounts: async () => [],
    brokerCredentials: async () => credentials,
    currentPortfolio: async () => snapshot,
    portfolioSnapshots: async () => [],
    portfolioSnapshotHistory: async () => ({
      items: [],
      nextCursor: null,
      hasMore: false,
    }),
    validateBrokerCredential: async () => ({}) as never,
    syncBrokerCredential: async () => snapshot,
    updateBrokerCredential: async () => ({}) as never,
    removeBrokerCredential: async () => ({}) as never,
  };

  const service = createPortfolioService(apiClient);

  assert.equal(
    await service.refreshBrokerCredentials("account-1", "token"),
    credentials,
  );
});

test("portfolio service leaves refresh failures available to UI recovery", async () => {
  const apiClient: PortfolioApiClient = {
    connectedAccounts: async () => [],
    brokerCredentials: async () => {
      throw new Error("refresh failed");
    },
    currentPortfolio: async () => snapshot,
    portfolioSnapshots: async () => [],
    portfolioSnapshotHistory: async () => ({
      items: [],
      nextCursor: null,
      hasMore: false,
    }),
    validateBrokerCredential: async () => ({}) as never,
    syncBrokerCredential: async () => snapshot,
    updateBrokerCredential: async () => ({}) as never,
    removeBrokerCredential: async () => ({}) as never,
  };

  await assert.rejects(
    createPortfolioService(apiClient).refreshBrokerCredentials("account-1"),
    /refresh failed/,
  );
});

test("portfolio service surfaces mutation failures for UI recovery", async () => {
  const apiError = new Error("mutation failed");
  const apiClient: PortfolioApiClient = {
    connectedAccounts: async () => [],
    brokerCredentials: async () => [],
    currentPortfolio: async () => snapshot,
    portfolioSnapshots: async () => [],
    portfolioSnapshotHistory: async () => ({
      items: [],
      nextCursor: null,
      hasMore: false,
    }),
    validateBrokerCredential: async () => ({}) as never,
    syncBrokerCredential: async () => snapshot,
    updateBrokerCredential: async () => {
      throw apiError;
    },
    removeBrokerCredential: async () => {
      throw apiError;
    },
  };
  const service = createPortfolioService(apiClient);

  await assert.rejects(
    service.updateBrokerCredential("account-1", "credential-1", {} as never),
    /mutation failed/,
  );
  await assert.rejects(
    service.removeBrokerCredential("account-1", "credential-1"),
    /mutation failed/,
  );
});

const brokerCredential = (overrides = {}): BrokerCredential =>
  ({
    id: "credential-1",
    connectedBrokerAccountId: "connected-1",
    platformAccountId: "account-1",
    provider: "alpaca",
    environment: "paper",
    credentialSource: "user_supplied",
    secretLast4: "1234",
    providerAccountId: null,
    status: "active",
    isDefault: true,
    lastValidatedAt: null,
    lastUsedAt: null,
    createdAt: "2026-05-27T04:00:00Z",
    readinessStatus: "validated",
    validationStatus: "validated",
    syncStatus: "ready",
    executionStatus: "ready",
    ...overrides,
  }) as BrokerCredential;

test("broker mutation fallbacks reconcile scoped defaults", () => {
  const previous = brokerCredential();
  const replacement = brokerCredential({
    id: "credential-2",
    isDefault: false,
  });
  const promoted = brokerCredential({
    id: "credential-2",
    isDefault: true,
  });

  const afterUpdate = reconcileBrokerCredentialUpdate(
    [previous, replacement],
    previous,
    promoted,
  );
  assert.deepEqual(
    afterUpdate.map((credential) => [credential.id, credential.isDefault]),
    [
      ["credential-1", false],
      ["credential-2", true],
    ],
  );

  const revoked = { ...promoted, isDefault: false };
  const afterRemoval = reconcileBrokerCredentialRemoval(
    afterUpdate,
    revoked,
    promoted.isDefault,
  );
  assert.deepEqual(afterRemoval, [{ ...previous, isDefault: true }]);
  assert.equal(clearRemovedBrokerCredentialEditor(promoted, promoted), null);
  assert.equal(
    clearRemovedBrokerCredentialEditor(previous, promoted),
    previous,
  );
  assert.equal(clearRemovedBrokerCredentialEditor(null, promoted), null);
});

test("broker mutation fallbacks clear legacy defaults when refreshing fails", () => {
  const previous = brokerCredential();
  const replacement = brokerCredential({
    id: "credential-2",
    isDefault: false,
    status: "pending_validation",
  });
  const legacyInvalid = brokerCredential({
    id: "credential-3",
    isDefault: true,
    status: "invalid",
  });
  const updated = { ...previous, isDefault: false };

  assert.deepEqual(
    reconcileBrokerCredentialUpdate(
      [previous, replacement, legacyInvalid],
      previous,
      updated,
    ).map((credential) => [credential.id, credential.isDefault]),
    [
      ["credential-1", false],
      ["credential-2", true],
      ["credential-3", false],
    ],
  );

  assert.deepEqual(
    reconcileBrokerCredentialRemoval(
      [previous, replacement, legacyInvalid],
      previous,
      true,
    ).map((credential) => [credential.id, credential.isDefault]),
    [
      ["credential-2", true],
      ["credential-3", false],
    ],
  );
});
