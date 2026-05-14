"use client";

import type {
  AuditEvent,
  BacktestResult,
  PaperOrder,
  PaperOrderPreview,
  PortfolioSnapshot,
  SingleStockDecision,
  StrategyComparisonItem,
  StrategyVersion,
} from "@stakes/contracts";

const apiBaseUrl =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ??
  "http://127.0.0.1:8000";

type JsonValue =
  | string
  | number
  | boolean
  | null
  | JsonValue[]
  | { [key: string]: JsonValue };

export type Me = {
  userId: string;
  email: string;
  profileType: "admin" | "regular_user";
  activePlatformAccountId: string | null;
  accessiblePlatformAccountIds: string[];
};

export type PlatformAccountView = {
  id: string;
  name: string;
  status: "active" | "suspended" | "archived" | "disabled";
  defaultCurrency: string;
  createdAt: string;
  allowedAssetClasses: string[];
  featureFlags: string[];
  riskLimits: {
    maxStrategyAllocation: string;
    maxSinglePosition: string;
    minCashBuffer: string;
  };
  memberCount: number;
  killSwitch: "inactive" | "armed";
};

export type UserProfile = {
  userId: string;
  email: string;
  displayName: string;
  profileType: "admin" | "regular_user";
  status: "active" | "invited" | "disabled" | "archived";
  assignedPlatformAccountId: string | null;
  accessiblePlatformAccountIds: string[];
  allowedActions: string[];
  restrictedActions: string[];
  lastLoginAt: string;
};

export type ConnectedAccountSummary = {
  id: string;
  platformAccountId: string;
  provider: "Alpaca" | "Manual CSV";
  nickname: string;
  kind: "paper" | "live_read_only" | "live_executable";
  equity: number;
  cash: number;
  buyingPower: number;
  freshness: "fresh" | "stale" | "incomplete" | "missing";
  reconciliationStatus: "reconciled" | "unreconciled";
  syncStatus: "synced" | "needs_sync";
  requestMetadata: PortfolioSnapshot["requestMetadata"];
};

function camelizeKey(key: string) {
  return key.replace(/_([a-z])/g, (_, letter: string) => letter.toUpperCase());
}

function snakifyKey(key: string) {
  return key.replace(/[A-Z]/g, (letter) => `_${letter.toLowerCase()}`);
}

function transformKeys(value: JsonValue, keyTransform: (key: string) => string): JsonValue {
  if (Array.isArray(value)) {
    return value.map((item) => transformKeys(item, keyTransform));
  }
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [
        keyTransform(key),
        transformKeys(item, keyTransform),
      ]),
    );
  }
  return value;
}

function toCamel<T>(value: JsonValue): T {
  return transformKeys(value, camelizeKey) as T;
}

function toSnake(value: JsonValue): JsonValue {
  return transformKeys(value, snakifyKey);
}

async function apiFetch<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PATCH";
    token?: string | null;
    body?: JsonValue;
  } = {},
) {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    method: options.method ?? "GET",
    headers: {
      Accept: "application/json",
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.token ? { Authorization: `Bearer ${options.token}` } : {}),
    },
    body: options.body ? JSON.stringify(toSnake(options.body)) : undefined,
  });

  if (!response.ok) {
    const detail = await response.text();
    throw new Error(detail || `API request failed: ${response.status}`);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return toCamel<T>((await response.json()) as JsonValue);
}

export const stakesApi = {
  me: (token?: string | null) => apiFetch<Me>("/me", { token }),
  profile: (token?: string | null) =>
    apiFetch<UserProfile>("/me/profile", { token }),
  accounts: (token?: string | null) =>
    apiFetch<PlatformAccountView[]>("/me/accounts", { token }),
  platformAccount: (accountId: string, token?: string | null) =>
    apiFetch<PlatformAccountView>(`/platform-accounts/${accountId}`, { token }),
  platformAccountUsers: (accountId: string, token?: string | null) =>
    apiFetch<UserProfile[]>(`/platform-accounts/${accountId}/users`, { token }),
  connectedAccounts: (accountId: string, token?: string | null) =>
    apiFetch<ConnectedAccountSummary[]>(
      `/accounts/${accountId}/connected-accounts`,
      { token },
    ),
  currentPortfolio: (accountId: string, token?: string | null) =>
    apiFetch<PortfolioSnapshot>(`/accounts/${accountId}/portfolio/current`, {
      token,
    }),
  portfolioSnapshots: (accountId: string, token?: string | null) =>
    apiFetch<PortfolioSnapshot[]>(`/accounts/${accountId}/portfolio/snapshots`, {
      token,
    }),
  strategies: (accountId: string, token?: string | null) =>
    apiFetch<StrategyVersion[]>(`/accounts/${accountId}/strategies`, { token }),
  createStrategy: (
    accountId: string,
    body: JsonValue,
    token?: string | null,
  ) =>
    apiFetch<StrategyVersion>(`/accounts/${accountId}/strategies`, {
      method: "POST",
      token,
      body,
    }),
  backtests: (accountId: string, token?: string | null) =>
    apiFetch<BacktestResult[]>(`/accounts/${accountId}/backtests`, { token }),
  comparisons: (accountId: string, token?: string | null) =>
    apiFetch<StrategyComparisonItem[]>(
      `/accounts/${accountId}/strategy-comparisons`,
      { token },
    ),
  decision: (accountId: string, strategyId: string, token?: string | null) =>
    apiFetch<SingleStockDecision>(
      `/accounts/${accountId}/strategies/${strategyId}/decision/current`,
      { token },
    ),
  orderPreview: (accountId: string, strategyId: string, token?: string | null) =>
    apiFetch<PaperOrderPreview>(
      `/accounts/${accountId}/strategies/${strategyId}/order-preview`,
      { method: "POST", token },
    ),
  paperOrders: (accountId: string, token?: string | null) =>
    apiFetch<PaperOrder[]>(`/accounts/${accountId}/paper-orders`, { token }),
  auditEvents: (accountId: string, token?: string | null) =>
    apiFetch<AuditEvent[]>(`/accounts/${accountId}/audit-events`, { token }),
};

export { apiBaseUrl };

