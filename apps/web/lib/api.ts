"use client";

import type {
  AutomationCyclePage,
  AutomationDeploymentSummary as ContractAutomationDeploymentSummary,
  AuditEvent,
  BacktestResult,
  CreateBacktestRequest,
  UpdateStrategyDraftRequest,
  BrokerCredential,
  BrokerIntegrationSetup,
  BrokerCredentialResolution,
  BrokerCredentialResolutionRequest,
  BrokerCredentialValidation,
  BrokerFallbackPolicy,
  RepositionProposal,
  RepositionPaperPreview,
  ScanRun,
  TradePlan,
  TradePlanEvent,
  TradePlanState,
  CreateAlpacaBrokerCredentialRequest,
  CreatePredictionMarketRealOrderPreviewRequest,
  CreatePredictionMarketRealOrderSubmitRequest,
  CreatePredictionMarketRiskEvaluationRequest,
  CreatePredictionMarketSimulatedOrderPreviewRequest,
  CreatePredictionMarketWatchlistItemRequest,
  CreateSchwabBrokerCredentialsRequest,
  CreateRobinhoodBrokerCredentialRequest,
  CreateRobinhoodBrokerCredentialsRequest,
  CreateSchwabBrokerCredentialRequest,
  CreateAutomationDeploymentRequest,
  EmergencyStopRequest,
  ExecutionControls,
  ManualPaperOrderRequest,
  PaperOrderActionRequest,
  PaperOrderReplaceRequest,
  PaperOrderRecovery,
  RobinhoodCryptoAccountDiscoveryRequest,
  RobinhoodCryptoAccountDiscoveryResponse,
  ValidateAlpacaBrokerCredentialRequest,
  UpdateBrokerFallbackPolicyRequest,
  UpdateBrokerCredentialRequest,
  SchwabOAuthAccountDiscoveryRequest,
  SchwabOAuthAccountDiscoveryResponse,
  SchwabOAuthConnectDiscoveredAccountsRequest,
  SchwabOAuthConnectRequest,
  SchwabOAuthStartRequest,
  SchwabOAuthStartResponse,
  PaperOrder,
  PaperOrderPreview,
  PriceHistory,
  PortfolioSnapshot,
  PortfolioSnapshotHistoryPage,
  PerformanceAttribution,
  PilotEnrollment,
  ProviderRequestMetadata,
  PredictionMarketComplianceGateResponse,
  PredictionMarketCredentialReadinessResponse,
  PredictionMarketDetailResponse,
  PredictionMarketIntegrationSetup,
  PredictionMarketMetadataSyncGateResponse,
  PredictionMarketOperationsReadinessResponse,
  PredictionMarketOrderbookResponse,
  PredictionMarketOrderbookSyncGateResponse,
  PredictionMarketPositionsResponse,
  PredictionMarketPositionSyncGateResponse,
  PredictionMarketPositionStatus,
  PredictionMarketRealOrderCancelGateResponse,
  PredictionMarketRealOrderPreviewGateResponse,
  PredictionMarketRealOrderReconciliationGateResponse,
  PredictionMarketRealOrderStatus,
  PredictionMarketRealOrderSubmitGateResponse,
  PredictionMarketRealOrdersResponse,
  PredictionMarketRedemptionGateResponse,
  PredictionMarketResolutionSyncGateResponse,
  PredictionMarketRiskEvaluationResponse,
  PredictionMarketRiskPolicyResponse,
  PredictionMarketSearchResponse,
  PredictionMarketSimulatedOrderPreviewsResponse,
  PredictionMarketStatus,
  PredictionMarketStrategyIdeasResponse,
  PredictionMarketWatchlistResponse,
  CreateRiskOverrideRequest as ContractCreateRiskOverrideRequest,
  RiskOverride as ContractRiskOverride,
  ReleaseGateReadinessResponse,
  ReleaseGateSignoffRequest,
  Decision,
  StrategyComparisonItem,
  StrategyLifecycleTransitionRequest,
  StrategyPolicy,
  StrategyPolicyRevisionRequest,
  StrategyVersion,
  StrategyEvidenceAssessment,
  TradeCall,
  UpdatePredictionMarketWatchlistItemRequest,
  JobSummary as ContractJobSummary,
  JobDetail as ContractJobDetail,
  MeResponse,
  PlatformAccountView as ContractPlatformAccountView,
  UserProfileResponse,
} from "@stakes/contracts";
import {
  API_CONTRACT_VERSION,
  AuditEventSchema,
  AutomationCyclePageSchema,
  AutomationDeploymentSummarySchema,
  AccountSettingsSchema,
  AlertSummarySchema,
  BacktestEquityCurvePointSchema,
  BacktestResultSchema,
  BacktestTradeSchema,
  BrokerCredentialResolutionSchema,
  BrokerCredentialSchema,
  BrokerCredentialValidationSchema,
  BrokerFallbackPolicySchema,
  BrokerIntegrationSetupSchema,
  ConnectedAccountResponseSchema,
  DecisionSchema,
  ExecutionControlsSchema,
  ErrorEnvelopeSchema,
  JobSummarySchema,
  JobDetailSchema,
  MeResponseSchema,
  PerformanceAttributionSchema,
  PlatformAccountViewSchema,
  PortfolioSnapshotHistoryPageSchema,
  PortfolioSnapshotSchema,
  RepositionProposalSchema,
  RepositionPaperPreviewSchema,
  ScanRunSchema,
  TradePlanEventSchema,
  TradePlanSchema,
  PaperOrderPreviewSchema,
  PaperOrderRecoverySchema,
  PaperOrderSchema,
  PilotEnrollmentSchema,
  PriceHistorySchema,
  ProviderRequestSchema,
  PredictionMarketComplianceGateResponseSchema,
  PredictionMarketCredentialReadinessResponseSchema,
  PredictionMarketDetailResponseSchema,
  PredictionMarketIntegrationSetupSchema,
  PredictionMarketMetadataSyncGateResponseSchema,
  PredictionMarketOperationsReadinessResponseSchema,
  PredictionMarketOrderbookResponseSchema,
  PredictionMarketOrderbookSyncGateResponseSchema,
  PredictionMarketPositionsResponseSchema,
  PredictionMarketPositionSyncGateResponseSchema,
  PredictionMarketRealOrderCancelGateResponseSchema,
  PredictionMarketRealOrderPreviewGateResponseSchema,
  PredictionMarketRealOrderReconciliationGateResponseSchema,
  PredictionMarketRealOrderSubmitGateResponseSchema,
  PredictionMarketRealOrdersResponseSchema,
  PredictionMarketRedemptionGateResponseSchema,
  PredictionMarketResolutionSyncGateResponseSchema,
  PredictionMarketRiskEvaluationResponseSchema,
  PredictionMarketRiskPolicyResponseSchema,
  PredictionMarketSearchResponseSchema,
  PredictionMarketSimulatedOrderPreviewsResponseSchema,
  PredictionMarketStrategyIdeasResponseSchema,
  PredictionMarketWatchlistResponseSchema,
  ReleaseGateReadinessResponseSchema,
  RiskCheckSchema,
  RiskOverrideSchema,
  RiskPolicySchema,
  RobinhoodCryptoAccountDiscoveryResponseSchema,
  SchwabOAuthAccountDiscoveryResponseSchema,
  SchwabOAuthStartResponseSchema,
  StrategyComparisonItemSchema,
  StrategyPolicySchema,
  StrategyVersionSchema,
  StrategyEvidenceAssessmentSchema,
  SupportedStrategySymbolsSchema,
  TradeCallSchema,
  RetentionPolicySchema,
  UserProfileResponseSchema,
} from "@stakes/contracts";
import { z, type ZodTypeAny } from "zod";

const apiBaseUrl =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ??
  "http://127.0.0.1:8000";

type JsonValue =
  string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };

export type Me = MeResponse;

export type PredictionMarketSearchParams = {
  query?: string;
  status?: PredictionMarketStatus | null;
  limit?: number;
  category?: string;
  tag?: string;
  minVolumeUsd?: number;
  minLiquidityUsd?: number;
  closeAfter?: string;
  closeBefore?: string;
};

export type PlatformAccountView = ContractPlatformAccountView;

export type UserProfile = UserProfileResponse;

export type ConnectedAccountSummary = {
  id: string;
  platformAccountId: string;
  provider: "Alpaca" | "Manual CSV" | "Charles Schwab" | "Robinhood Crypto";
  nickname: string;
  kind: "paper" | "live_read_only" | "live_executable";
  status?: "active" | "inactive";
  equity: number;
  cash: number;
  buyingPower: number;
  freshness: "fresh" | "stale" | "incomplete" | "missing";
  reconciliationStatus: "reconciled" | "unreconciled";
  syncStatus: "synced" | "needs_sync";
  requestMetadata: PortfolioSnapshot["requestMetadata"];
  providerAccountId?: string | null;
  capabilities?: string[];
  lastAttemptedRefreshAt?: string | null;
  lastSuccessfulRefreshAt?: string | null;
  syncError?: string | null;
};

export type DeploymentSummary = ContractAutomationDeploymentSummary;

export type JobSummary = ContractJobSummary;
export type JobDetail = ContractJobDetail;

export type AlertSummary = {
  id: string;
  platformAccountId: string;
  severity: "info" | "warning" | "critical";
  title: string;
  reasonCodes: string[];
  createdAt: string;
  acknowledged: boolean;
};

export type RiskPolicy = {
  platformAccountId: string;
  noMargin: boolean;
  noShorting: boolean;
  noOptions: boolean;
  paperOnly: boolean;
  cashBufferPct: number;
  maxSinglePositionPct: number;
  maxStrategyAllocationPct: number;
  maxStrategyDrawdownPct: number;
  dataFreshnessToleranceMinutes: number;
  confidenceThreshold: number;
};

export type RiskCheck = {
  id: string;
  platformAccountId: string;
  scope: "account" | "aggregate";
  gate:
    | "decision"
    | "confidence"
    | "portfolio"
    | "account"
    | "cash"
    | "asset"
    | "strategy_allocation"
    | "strategy_drawdown";
  status: "passed" | "blocked";
  objectType: string;
  objectId: string;
  reasonCodes: string[];
  evaluatedAt: string;
  strategyId?: string | null;
  connectedFinancialAccountId?: string | null;
  currentValue?: number | null;
  limitValue?: number | null;
  remainingBudget?: number | null;
  unit?: "percent" | "currency" | null;
  overrideId?: string | null;
};

export type RiskOverride = ContractRiskOverride;
export type CreateRiskOverrideRequest = ContractCreateRiskOverrideRequest;

export type ProviderRequest = {
  id: string;
  platformAccountId: string;
  provider: "ALPACA" | "SCHWAB" | "ROBINHOOD" | "POLYMARKET";
  providerEnvironment: "paper" | "live" | "real";
  endpointFamily: string;
  requestType: string;
  symbols: string[];
  timeframe: string | null;
  feed: string | null;
  adjustment: string | null;
  requestHash: string;
  responseHash: string | null;
  barCount: number | null;
  missingDataFlags: string[];
  providerRequestId: string;
  retrievedAt: string;
  expiresAt: string;
  error: string | null;
  rawPayloadStored: false;
  source: "provider" | "static_fixture";
};

export type AccountSettings = {
  platformAccountId: string;
  decisionSettings: Record<string, string>;
  riskSettings: Record<string, string>;
  alpacaDataSettings: Record<string, string>;
  confidenceThresholds: Record<string, string>;
  cacheTtls: Record<string, string>;
  supportedStrategySymbols: string[];
  rawDebugPayloadsEnabled: boolean;
};

export type SupportedStrategySymbols = {
  platformAccountId: string;
  symbols: string[];
  fallbackSymbols: string[];
};

export type RetentionPolicy = {
  platformAccountId: string;
  decisionRunsDays: number;
  backtestResultsDays: number;
  auditEventsDays: number;
  providerRequestMetadataDays: number;
  rawDebugPayloadDays: number;
  portfolioSnapshotHistoryDays: number;
  rawDebugPayloadsEnabled: boolean;
  fullHistoricalOhlcvPersisted: boolean;
};

export type ReleaseGateReadiness = ReleaseGateReadinessResponse;
export type ReleaseGateSignoff = ReleaseGateSignoffRequest;

export type BacktestTrade = {
  tradeId: string;
  backtestId: string;
  platformAccountId: string;
  strategyId: string;
  strategyVersionId: string;
  symbol: string;
  side: "buy" | "sell";
  quantity: number;
  price: number;
  notional: number;
  cashBalanceAfter: number;
  stockAllocationAfterPct: number;
  cashAllocationAfterPct: number;
  decisionAction:
    "BUY" | "SELL" | "HOLD_STOCK" | "HOLD_CASH" | "REBALANCE" | "PAUSE";
  reasonCodes: string[];
  executedAt: string;
};

export type BacktestEquityCurvePoint = {
  backtestId: string;
  platformAccountId: string;
  timestamp: string;
  equity: number;
  stockMarketValue: number;
  cashBalance: number;
  stockAllocationPct: number;
  cashAllocationPct: number;
  drawdownPct: number;
};

function camelizeKey(key: string) {
  return key.replace(/_([a-z0-9])/g, (_, letter: string) =>
    letter.toUpperCase(),
  );
}

function snakifyKey(key: string) {
  return key.replace(/[A-Z]/g, (letter) => `_${letter.toLowerCase()}`);
}

function transformKeys(
  value: JsonValue,
  keyTransform: (key: string) => string,
): JsonValue {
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

function connectedAccountQuery(connectedFinancialAccountId?: string | null) {
  return connectedFinancialAccountId
    ? `?connected_financial_account_id=${encodeURIComponent(
        connectedFinancialAccountId,
      )}`
    : "";
}

type ApiErrorPayload = {
  code: string;
  category: string;
  message: string;
  retryable: boolean;
  details?: unknown;
};

export class ApiRequestError extends Error {
  readonly code: string;
  readonly category: string;
  readonly retryable: boolean;
  readonly details: unknown;

  constructor(payload: ApiErrorPayload) {
    super(payload.message);
    this.name = "ApiRequestError";
    this.code = payload.code;
    this.category = payload.category;
    this.retryable = payload.retryable;
    this.details = payload.details;
  }
}

function parseApiError(detail: string, fallback: string): ApiErrorPayload {
  try {
    const parsed = JSON.parse(detail) as { error?: unknown };
    const validated = ErrorEnvelopeSchema.safeParse(parsed.error);
    if (validated.success) {
      return validated.data;
    }
  } catch {
    // The legacy adapter below handles non-JSON responses.
  }
  return parseLegacyApiError(detail, fallback);
}

function parseLegacyApiError(
  detail: string,
  fallback: string,
): ApiErrorPayload {
  let message = detail || fallback;
  let code = "HTTP_ERROR";
  let category = "validation";
  let retryable = false;
  let details: unknown;
  try {
    const parsed = JSON.parse(detail) as {
      detail?: unknown;
      error?: Record<string, unknown>;
    };
    const envelope = parsed.error;
    if (envelope && typeof envelope.message === "string") {
      code = typeof envelope.code === "string" ? envelope.code : code;
      category =
        typeof envelope.category === "string" ? envelope.category : category;
      message = envelope.message;
      retryable = envelope.retryable === true;
      details = envelope.details;
      return { code, category, message, retryable, details };
    }
    const apiDetail = parsed.detail;
    if (Array.isArray(apiDetail)) {
      const firstError = apiDetail.find(
        (item) => item && typeof item === "object",
      ) as { msg?: unknown; loc?: unknown } | undefined;
      if (typeof firstError?.msg === "string") {
        const location = Array.isArray(firstError.loc)
          ? firstError.loc.filter((part) => part !== "body").join(".")
          : "";
        message = location ? `${location}: ${firstError.msg}` : firstError.msg;
      }
    }
    if (
      apiDetail &&
      typeof apiDetail === "object" &&
      !Array.isArray(apiDetail)
    ) {
      const fields = apiDetail as {
        code?: unknown;
        message?: unknown;
        symbol?: unknown;
      };
      if (typeof fields.message === "string") {
        message = fields.message;
      }
      if (
        fields.code === "ASSET_NOT_FOUND" ||
        fields.code === "ALPACA_ASSET_NOT_FOUND"
      ) {
        message =
          typeof fields.symbol === "string"
            ? `${fields.symbol} was not found as a tradable Alpaca paper equity or ETF.`
            : "The selected symbol was not found as a tradable Alpaca paper equity or ETF.";
      } else if (typeof fields.code === "string") {
        message = fields.code;
      }
      code = typeof fields.code === "string" ? fields.code : code;
      category =
        typeof (fields as { category?: unknown }).category === "string"
          ? (fields as { category: string }).category
          : category;
      retryable = (fields as { retryable?: unknown }).retryable === true;
      details = fields;
    }
    if (typeof apiDetail === "string") {
      message = apiDetail;
    }
  } catch {
    // Fall back to the raw response text below.
  }
  return { code, category, message, retryable, details };
}

async function apiFetch<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PATCH" | "DELETE";
    token?: string | null;
    body?: JsonValue;
    responseSchema?: ZodTypeAny;
  } = {},
): Promise<T> {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    method: options.method ?? "GET",
    headers: {
      Accept: "application/json",
      "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.token ? { Authorization: `Bearer ${options.token}` } : {}),
    },
    body: options.body ? JSON.stringify(toSnake(options.body)) : undefined,
  });

  const contractVersion = response.headers.get("x-stakes-contract-version");
  if (contractVersion !== String(API_CONTRACT_VERSION)) {
    throw new ApiRequestError({
      code: "API_CONTRACT_VERSION_UNSUPPORTED",
      category: "contract",
      message: "The API returned an unsupported contract version.",
      retryable: false,
      details: {
        path,
        expected: API_CONTRACT_VERSION,
        received: contractVersion,
      },
    });
  }

  if (!response.ok) {
    const detail = await response.text();
    throw new ApiRequestError(
      parseApiError(detail, `API request failed: ${response.status}`),
    );
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const value = toCamel<T>((await response.json()) as JsonValue);
  if (!options.responseSchema) {
    return value;
  }

  const parsed = options.responseSchema.safeParse(value);
  if (!parsed.success) {
    const firstIssue = parsed.error.issues[0];
    const issueSummary = firstIssue
      ? ` at ${firstIssue.path.join(".") || "(root)"}: ${firstIssue.message}`
      : "";
    throw new ApiRequestError({
      code: "API_CONTRACT_INVALID",
      category: "contract",
      message: `The API returned data that does not match its contract (${path.split("?")[0]}${issueSummary}).`,
      retryable: false,
      details: {
        path,
        issues: parsed.error.issues.map(
          ({ code, message, path: issuePath }) => ({
            code,
            message,
            path: issuePath,
          }),
        ),
      },
    });
  }
  return parsed.data as T;
}

export const stakesApi = {
  me: (token?: string | null) =>
    apiFetch<Me>("/me", { token, responseSchema: MeResponseSchema }),
  profile: (token?: string | null) =>
    apiFetch<UserProfile>("/me/profile", {
      token,
      responseSchema: UserProfileResponseSchema,
    }),
  accounts: (token?: string | null) =>
    apiFetch<PlatformAccountView[]>("/me/accounts", {
      token,
      responseSchema: z.array(PlatformAccountViewSchema),
    }),
  setActiveAccount: (accountId: string, token?: string | null) =>
    apiFetch<Me>("/me/active-account", {
      method: "POST",
      token,
      body: { platformAccountId: accountId },
      responseSchema: MeResponseSchema,
    }),
  platformAccount: (accountId: string, token?: string | null) =>
    apiFetch<PlatformAccountView>(`/platform-accounts/${accountId}`, {
      token,
      responseSchema: PlatformAccountViewSchema,
    }),
  platformAccountUsers: (accountId: string, token?: string | null) =>
    apiFetch<UserProfile[]>(`/platform-accounts/${accountId}/users`, {
      token,
      responseSchema: z.array(UserProfileResponseSchema),
    }),
  connectedAccounts: (accountId: string, token?: string | null) =>
    apiFetch<ConnectedAccountSummary[]>(
      `/accounts/${accountId}/connected-accounts`,
      { token, responseSchema: z.array(ConnectedAccountResponseSchema) },
    ),
  brokerIntegrations: (token?: string | null) =>
    apiFetch<BrokerIntegrationSetup[]>("/broker-integrations", {
      token,
      responseSchema: z.array(BrokerIntegrationSetupSchema),
    }),
  predictionMarketIntegrations: (token?: string | null) =>
    apiFetch<PredictionMarketIntegrationSetup[]>(
      "/prediction-market-integrations",
      {
        token,
        responseSchema: z.array(PredictionMarketIntegrationSetupSchema),
      },
    ),
  predictionMarketSearch: (
    accountId: string,
    params: PredictionMarketSearchParams = {},
    token?: string | null,
  ) => {
    const searchParams = new URLSearchParams();
    if (params.query) {
      searchParams.set("query", params.query);
    }
    if (params.status) {
      searchParams.set("status", params.status);
    }
    if (params.limit) {
      searchParams.set("limit", String(params.limit));
    }
    if (params.category) {
      searchParams.set("category", params.category);
    }
    if (params.tag) {
      searchParams.set("tag", params.tag);
    }
    if (params.minVolumeUsd !== undefined) {
      searchParams.set("minVolumeUsd", String(params.minVolumeUsd));
    }
    if (params.minLiquidityUsd !== undefined) {
      searchParams.set("minLiquidityUsd", String(params.minLiquidityUsd));
    }
    if (params.closeAfter) {
      searchParams.set("closeAfter", params.closeAfter);
    }
    if (params.closeBefore) {
      searchParams.set("closeBefore", params.closeBefore);
    }
    const queryString = searchParams.toString();
    return apiFetch<PredictionMarketSearchResponse>(
      `/accounts/${accountId}/prediction-markets/search${
        queryString ? `?${queryString}` : ""
      }`,
      { token, responseSchema: PredictionMarketSearchResponseSchema },
    );
  },
  predictionMarketDetail: (
    accountId: string,
    marketId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketDetailResponse>(
      `/accounts/${accountId}/prediction-markets/markets/${encodeURIComponent(
        marketId,
      )}`,
      { token, responseSchema: PredictionMarketDetailResponseSchema },
    ),
  createPredictionMarketMetadataSyncGate: (
    accountId: string,
    marketId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketMetadataSyncGateResponse>(
      `/accounts/${accountId}/prediction-markets/markets/${encodeURIComponent(
        marketId,
      )}/sync`,
      {
        method: "POST",
        token,
        responseSchema: PredictionMarketMetadataSyncGateResponseSchema,
      },
    ),
  predictionMarketOrderbook: (
    accountId: string,
    marketId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketOrderbookResponse>(
      `/accounts/${accountId}/prediction-markets/markets/${encodeURIComponent(
        marketId,
      )}/orderbook`,
      { token, responseSchema: PredictionMarketOrderbookResponseSchema },
    ),
  createPredictionMarketOrderbookSyncGate: (
    accountId: string,
    marketId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketOrderbookSyncGateResponse>(
      `/accounts/${accountId}/prediction-markets/markets/${encodeURIComponent(
        marketId,
      )}/orderbook/sync`,
      {
        method: "POST",
        token,
        responseSchema: PredictionMarketOrderbookSyncGateResponseSchema,
      },
    ),
  predictionMarketCredentialReadiness: (
    accountId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketCredentialReadinessResponse>(
      `/accounts/${accountId}/prediction-markets/credential-readiness`,
      {
        token,
        responseSchema: PredictionMarketCredentialReadinessResponseSchema,
      },
    ),
  predictionMarketComplianceGate: (accountId: string, token?: string | null) =>
    apiFetch<PredictionMarketComplianceGateResponse>(
      `/accounts/${accountId}/prediction-markets/compliance-gate`,
      { token, responseSchema: PredictionMarketComplianceGateResponseSchema },
    ),
  predictionMarketRedemptionGate: (accountId: string, token?: string | null) =>
    apiFetch<PredictionMarketRedemptionGateResponse>(
      `/accounts/${accountId}/prediction-markets/redemption-gate`,
      { token, responseSchema: PredictionMarketRedemptionGateResponseSchema },
    ),
  createPredictionMarketResolutionSyncGate: (
    accountId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketResolutionSyncGateResponse>(
      `/accounts/${accountId}/prediction-markets/resolutions/sync`,
      {
        method: "POST",
        token,
        responseSchema: PredictionMarketResolutionSyncGateResponseSchema,
      },
    ),
  predictionMarketRiskPolicy: (accountId: string, token?: string | null) =>
    apiFetch<PredictionMarketRiskPolicyResponse>(
      `/accounts/${accountId}/prediction-markets/risk-policy`,
      { token, responseSchema: PredictionMarketRiskPolicyResponseSchema },
    ),
  predictionMarketStrategyIdeas: (accountId: string, token?: string | null) =>
    apiFetch<PredictionMarketStrategyIdeasResponse>(
      `/accounts/${accountId}/prediction-markets/strategy-ideas`,
      { token, responseSchema: PredictionMarketStrategyIdeasResponseSchema },
    ),
  predictionMarketOperationsReadiness: (
    accountId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketOperationsReadinessResponse>(
      `/accounts/${accountId}/prediction-markets/operations-readiness`,
      {
        token,
        responseSchema: PredictionMarketOperationsReadinessResponseSchema,
      },
    ),
  createPredictionMarketRiskEvaluation: (
    accountId: string,
    body: CreatePredictionMarketRiskEvaluationRequest,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketRiskEvaluationResponse>(
      `/accounts/${accountId}/prediction-markets/risk-checks`,
      {
        method: "POST",
        token,
        body,
        responseSchema: PredictionMarketRiskEvaluationResponseSchema,
      },
    ),
  createPredictionMarketRealOrderPreviewGate: (
    accountId: string,
    body: CreatePredictionMarketRealOrderPreviewRequest,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketRealOrderPreviewGateResponse>(
      `/accounts/${accountId}/prediction-markets/real-order-previews`,
      {
        method: "POST",
        token,
        body,
        responseSchema: PredictionMarketRealOrderPreviewGateResponseSchema,
      },
    ),
  createPredictionMarketRealOrderSubmitGate: (
    accountId: string,
    body: CreatePredictionMarketRealOrderSubmitRequest,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketRealOrderSubmitGateResponse>(
      `/accounts/${accountId}/prediction-markets/real-orders`,
      {
        method: "POST",
        token,
        body,
        responseSchema: PredictionMarketRealOrderSubmitGateResponseSchema,
      },
    ),
  createPredictionMarketRealOrderCancelGate: (
    accountId: string,
    orderId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketRealOrderCancelGateResponse>(
      `/accounts/${accountId}/prediction-markets/real-orders/${encodeURIComponent(
        orderId,
      )}/cancel`,
      {
        method: "POST",
        token,
        responseSchema: PredictionMarketRealOrderCancelGateResponseSchema,
      },
    ),
  createPredictionMarketRealOrderReconciliationGate: (
    accountId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketRealOrderReconciliationGateResponse>(
      `/accounts/${accountId}/prediction-markets/real-orders/reconcile`,
      {
        method: "POST",
        token,
        responseSchema:
          PredictionMarketRealOrderReconciliationGateResponseSchema,
      },
    ),
  predictionMarketRealOrders: (
    accountId: string,
    params: {
      marketId?: string | null;
      status?: PredictionMarketRealOrderStatus | null;
    } = {},
    token?: string | null,
  ) => {
    const searchParams = new URLSearchParams();
    if (params.marketId) {
      searchParams.set("market_id", params.marketId);
    }
    if (params.status) {
      searchParams.set("status", params.status);
    }
    const queryString = searchParams.toString();
    return apiFetch<PredictionMarketRealOrdersResponse>(
      `/accounts/${accountId}/prediction-markets/real-orders${
        queryString ? `?${queryString}` : ""
      }`,
      { token, responseSchema: PredictionMarketRealOrdersResponseSchema },
    );
  },
  predictionMarketPositions: (
    accountId: string,
    params: {
      status?: PredictionMarketPositionStatus | null;
    } = {},
    token?: string | null,
  ) => {
    const searchParams = new URLSearchParams();
    if (params.status) {
      searchParams.set("status", params.status);
    }
    const queryString = searchParams.toString();
    return apiFetch<PredictionMarketPositionsResponse>(
      `/accounts/${accountId}/prediction-markets/positions${
        queryString ? `?${queryString}` : ""
      }`,
      { token, responseSchema: PredictionMarketPositionsResponseSchema },
    );
  },
  createPredictionMarketPositionSyncGate: (
    accountId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketPositionSyncGateResponse>(
      `/accounts/${accountId}/prediction-markets/positions/sync`,
      {
        method: "POST",
        token,
        responseSchema: PredictionMarketPositionSyncGateResponseSchema,
      },
    ),
  predictionMarketSimulatedOrderPreviews: (
    accountId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketSimulatedOrderPreviewsResponse>(
      `/accounts/${accountId}/prediction-markets/simulated-order-previews`,
      {
        token,
        responseSchema: PredictionMarketSimulatedOrderPreviewsResponseSchema,
      },
    ),
  createPredictionMarketSimulatedOrderPreview: (
    accountId: string,
    body: CreatePredictionMarketSimulatedOrderPreviewRequest,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketSimulatedOrderPreviewsResponse>(
      `/accounts/${accountId}/prediction-markets/simulated-order-previews`,
      {
        method: "POST",
        token,
        body,
        responseSchema: PredictionMarketSimulatedOrderPreviewsResponseSchema,
      },
    ),
  predictionMarketWatchlist: (accountId: string, token?: string | null) =>
    apiFetch<PredictionMarketWatchlistResponse>(
      `/accounts/${accountId}/prediction-markets/watchlist`,
      { token, responseSchema: PredictionMarketWatchlistResponseSchema },
    ),
  addPredictionMarketWatchlistItem: (
    accountId: string,
    body: CreatePredictionMarketWatchlistItemRequest,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketWatchlistResponse>(
      `/accounts/${accountId}/prediction-markets/watchlist`,
      {
        method: "POST",
        token,
        body,
        responseSchema: PredictionMarketWatchlistResponseSchema,
      },
    ),
  removePredictionMarketWatchlistItem: (
    accountId: string,
    marketId: string,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketWatchlistResponse>(
      `/accounts/${accountId}/prediction-markets/watchlist/${encodeURIComponent(
        marketId,
      )}`,
      {
        method: "DELETE",
        token,
        responseSchema: PredictionMarketWatchlistResponseSchema,
      },
    ),
  updatePredictionMarketWatchlistItem: (
    accountId: string,
    marketId: string,
    body: UpdatePredictionMarketWatchlistItemRequest,
    token?: string | null,
  ) =>
    apiFetch<PredictionMarketWatchlistResponse>(
      `/accounts/${accountId}/prediction-markets/watchlist/${encodeURIComponent(
        marketId,
      )}`,
      {
        method: "PATCH",
        token,
        body,
        responseSchema: PredictionMarketWatchlistResponseSchema,
      },
    ),
  brokerCredentials: (accountId: string, token?: string | null) =>
    apiFetch<BrokerCredential[]>(`/accounts/${accountId}/broker-credentials`, {
      token,
      responseSchema: z.array(BrokerCredentialSchema),
    }),
  updateBrokerCredential: (
    accountId: string,
    brokerCredentialId: string,
    body: UpdateBrokerCredentialRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredential>(
      `/accounts/${accountId}/broker-credentials/${brokerCredentialId}`,
      { method: "PATCH", token, body, responseSchema: BrokerCredentialSchema },
    ),
  removeBrokerCredential: (
    accountId: string,
    brokerCredentialId: string,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredential>(
      `/accounts/${accountId}/broker-credentials/${brokerCredentialId}`,
      { method: "DELETE", token, responseSchema: BrokerCredentialSchema },
    ),
  syncBrokerCredential: (
    accountId: string,
    brokerCredentialId: string,
    token?: string | null,
  ) =>
    apiFetch<PortfolioSnapshot>(
      `/accounts/${accountId}/broker-credentials/${brokerCredentialId}/sync`,
      {
        method: "POST",
        token,
        responseSchema: PortfolioSnapshotSchema,
      },
    ),
  brokerFallbackPolicy: (accountId: string, token?: string | null) =>
    apiFetch<BrokerFallbackPolicy>(
      `/accounts/${accountId}/broker-fallback-policy`,
      { token, responseSchema: BrokerFallbackPolicySchema },
    ),
  updateBrokerFallbackPolicy: (
    accountId: string,
    body: UpdateBrokerFallbackPolicyRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerFallbackPolicy>(
      `/accounts/${accountId}/broker-fallback-policy`,
      {
        method: "PATCH",
        token,
        body,
        responseSchema: BrokerFallbackPolicySchema,
      },
    ),
  resolveBrokerCredential: (
    accountId: string,
    body?: BrokerCredentialResolutionRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredentialResolution>(
      `/accounts/${accountId}/broker-credential-resolution`,
      {
        method: "POST",
        token,
        body,
        responseSchema: BrokerCredentialResolutionSchema,
      },
    ),
  validateAlpacaBrokerCredential: (
    accountId: string,
    body: ValidateAlpacaBrokerCredentialRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredentialValidation>(
      `/accounts/${accountId}/connected-accounts/alpaca/validate`,
      {
        method: "POST",
        token,
        body,
        responseSchema: BrokerCredentialValidationSchema,
      },
    ),
  validateBrokerCredential: (
    accountId: string,
    brokerCredentialId: string,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredentialValidation>(
      `/accounts/${accountId}/broker-credentials/${brokerCredentialId}/validate`,
      {
        method: "POST",
        token,
        responseSchema: BrokerCredentialValidationSchema,
      },
    ),
  connectAlpacaBrokerCredential: (
    accountId: string,
    body: CreateAlpacaBrokerCredentialRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredential>(
      `/accounts/${accountId}/connected-accounts/alpaca/connect`,
      { method: "POST", token, body, responseSchema: BrokerCredentialSchema },
    ),
  connectSchwabBrokerCredential: (
    accountId: string,
    body: CreateSchwabBrokerCredentialRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredential>(
      `/accounts/${accountId}/connected-accounts/schwab/connect`,
      { method: "POST", token, body, responseSchema: BrokerCredentialSchema },
    ),
  connectSchwabBrokerCredentials: (
    accountId: string,
    body: CreateSchwabBrokerCredentialsRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredential[]>(
      `/accounts/${accountId}/connected-accounts/schwab/connect-batch`,
      {
        method: "POST",
        token,
        body,
        responseSchema: z.array(BrokerCredentialSchema),
      },
    ),
  startSchwabOAuth: (
    accountId: string,
    body: SchwabOAuthStartRequest,
    token?: string | null,
  ) =>
    apiFetch<SchwabOAuthStartResponse>(
      `/accounts/${accountId}/connected-accounts/schwab/oauth/start`,
      {
        method: "POST",
        token,
        body,
        responseSchema: SchwabOAuthStartResponseSchema,
      },
    ),
  connectSchwabOAuthAccounts: (
    accountId: string,
    body: SchwabOAuthConnectRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredential[]>(
      `/accounts/${accountId}/connected-accounts/schwab/oauth/connect`,
      {
        method: "POST",
        token,
        body,
        responseSchema: z.array(BrokerCredentialSchema),
      },
    ),
  discoverSchwabOAuthAccounts: (
    accountId: string,
    body: SchwabOAuthAccountDiscoveryRequest,
    token?: string | null,
  ) =>
    apiFetch<SchwabOAuthAccountDiscoveryResponse>(
      `/accounts/${accountId}/connected-accounts/schwab/oauth/discover`,
      {
        method: "POST",
        token,
        body,
        responseSchema: SchwabOAuthAccountDiscoveryResponseSchema,
      },
    ),
  connectDiscoveredSchwabOAuthAccounts: (
    accountId: string,
    body: SchwabOAuthConnectDiscoveredAccountsRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredential[]>(
      `/accounts/${accountId}/connected-accounts/schwab/oauth/connect-discovered`,
      {
        method: "POST",
        token,
        body,
        responseSchema: z.array(BrokerCredentialSchema),
      },
    ),
  connectRobinhoodBrokerCredential: (
    accountId: string,
    body: CreateRobinhoodBrokerCredentialRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredential>(
      `/accounts/${accountId}/connected-accounts/robinhood/connect`,
      { method: "POST", token, body, responseSchema: BrokerCredentialSchema },
    ),
  connectRobinhoodBrokerCredentials: (
    accountId: string,
    body: CreateRobinhoodBrokerCredentialsRequest,
    token?: string | null,
  ) =>
    apiFetch<BrokerCredential[]>(
      `/accounts/${accountId}/connected-accounts/robinhood/connect-batch`,
      {
        method: "POST",
        token,
        body,
        responseSchema: z.array(BrokerCredentialSchema),
      },
    ),
  discoverRobinhoodCryptoAccounts: (
    accountId: string,
    body: RobinhoodCryptoAccountDiscoveryRequest,
    token?: string | null,
  ) =>
    apiFetch<RobinhoodCryptoAccountDiscoveryResponse>(
      `/accounts/${accountId}/connected-accounts/robinhood/discover`,
      {
        method: "POST",
        token,
        body,
        responseSchema: RobinhoodCryptoAccountDiscoveryResponseSchema,
      },
    ),
  currentPortfolio: (
    accountId: string,
    token?: string | null,
    connectedFinancialAccountId?: string | null,
  ) =>
    apiFetch<PortfolioSnapshot>(
      `/accounts/${accountId}/portfolio/current${connectedAccountQuery(
        connectedFinancialAccountId,
      )}`,
      { token, responseSchema: PortfolioSnapshotSchema },
    ),
  priceHistory: (
    accountId: string,
    symbol: string,
    startDate: string,
    endDate: string,
    token?: string | null,
  ) =>
    apiFetch<PriceHistory>(
      `/accounts/${accountId}/market-data/price-history?symbol=${encodeURIComponent(
        symbol,
      )}&start_date=${startDate}&end_date=${endDate}`,
      { token, responseSchema: PriceHistorySchema },
    ),
  portfolioSnapshots: (accountId: string, token?: string | null) =>
    apiFetch<PortfolioSnapshot[]>(
      `/accounts/${accountId}/portfolio/snapshots`,
      {
        token,
        responseSchema: z.array(PortfolioSnapshotSchema),
      },
    ),
  scans: (accountId: string, token?: string | null) =>
    apiFetch<ScanRun[]>(`/accounts/${accountId}/scans`, {
      token,
      responseSchema: z.array(ScanRunSchema),
    }),
  tradePlans: (
    accountId: string,
    params: { state?: TradePlanState; scanRunId?: string } = {},
    token?: string | null,
  ) => {
    const searchParams = new URLSearchParams();
    if (params.state) {
      searchParams.set("state", params.state);
    }
    if (params.scanRunId) {
      searchParams.set("scan_run_id", params.scanRunId);
    }
    const query = searchParams.toString();
    return apiFetch<TradePlan[]>(
      `/accounts/${accountId}/trade-plans${query ? `?${query}` : ""}`,
      { token, responseSchema: z.array(TradePlanSchema) },
    );
  },
  tradePlanEvents: (accountId: string, planId: string, token?: string | null) =>
    apiFetch<TradePlanEvent[]>(
      `/accounts/${accountId}/trade-plans/${planId}/events`,
      { token, responseSchema: z.array(TradePlanEventSchema) },
    ),
  tradeCall: (accountId: string, runId: string, token?: string | null) =>
    apiFetch<TradeCall>(`/accounts/${accountId}/trade-calls/${runId}`, {
      token,
      responseSchema: TradeCallSchema,
    }),
  repositionProposals: (
    accountId: string,
    params: {
      connectedFinancialAccountId?: string;
      status?: "open" | "superseded" | "converted";
    } = {},
    token?: string | null,
  ) => {
    const searchParams = new URLSearchParams();
    if (params.connectedFinancialAccountId) {
      searchParams.set(
        "connected_financial_account_id",
        params.connectedFinancialAccountId,
      );
    }
    if (params.status) {
      searchParams.set("status", params.status);
    }
    const query = searchParams.toString();
    return apiFetch<RepositionProposal[]>(
      `/accounts/${accountId}/reposition-proposals${query ? `?${query}` : ""}`,
      { token, responseSchema: z.array(RepositionProposalSchema) },
    );
  },
  repositionProposalPaperPreview: (
    accountId: string,
    proposalId: string,
    token?: string | null,
  ) =>
    apiFetch<RepositionPaperPreview>(
      `/accounts/${accountId}/reposition-proposals/${proposalId}/paper-preview`,
      { method: "POST", token, responseSchema: RepositionPaperPreviewSchema },
    ),
  portfolioSnapshotHistory: (
    accountId: string,
    params: {
      connectedFinancialAccountId?: string | null;
      limit?: number;
      cursor?: string | null;
    } = {},
    token?: string | null,
  ) => {
    const searchParams = new URLSearchParams();
    searchParams.set("limit", String(params.limit ?? 100));
    if (params.connectedFinancialAccountId) {
      searchParams.set(
        "connected_financial_account_id",
        params.connectedFinancialAccountId,
      );
    }
    if (params.cursor) {
      searchParams.set("cursor", params.cursor);
    }
    return apiFetch<PortfolioSnapshotHistoryPage>(
      `/accounts/${accountId}/portfolio/snapshot-history?${searchParams.toString()}`,
      { token, responseSchema: PortfolioSnapshotHistoryPageSchema },
    );
  },
  performanceAttribution: (accountId: string, token?: string | null) =>
    apiFetch<PerformanceAttribution>(
      `/accounts/${accountId}/performance/attribution`,
      { token, responseSchema: PerformanceAttributionSchema },
    ),
  deployments: (accountId: string, token?: string | null) =>
    apiFetch<DeploymentSummary[]>(`/accounts/${accountId}/deployments`, {
      token,
      responseSchema: z.array(AutomationDeploymentSummarySchema),
    }),
  automationCycles: (
    accountId: string,
    params: { limit?: number; cursor?: string | null } = {},
    token?: string | null,
  ) => {
    const searchParams = new URLSearchParams();
    searchParams.set("limit", String(params.limit ?? 100));
    if (params.cursor) {
      searchParams.set("cursor", params.cursor);
    }
    const query = searchParams.toString();
    return apiFetch<AutomationCyclePage>(
      `/accounts/${accountId}/automation-cycles${query ? `?${query}` : ""}`,
      { token, responseSchema: AutomationCyclePageSchema },
    );
  },
  createDeployment: (
    accountId: string,
    body: CreateAutomationDeploymentRequest,
    token?: string | null,
  ) =>
    apiFetch<DeploymentSummary>(`/accounts/${accountId}/deployments`, {
      method: "POST",
      token,
      body,
      responseSchema: AutomationDeploymentSummarySchema,
    }),
  jobs: (accountId: string, token?: string | null) =>
    apiFetch<JobSummary[]>(`/accounts/${accountId}/jobs`, {
      token,
      responseSchema: z.array(JobSummarySchema),
    }),
  jobDetail: (
    accountId: string,
    jobId: string,
    token?: string | null,
  ) =>
    apiFetch<JobDetail>(
      `/accounts/${encodeURIComponent(accountId)}/jobs/${encodeURIComponent(jobId)}`,
      { token, responseSchema: JobDetailSchema },
    ),
  alerts: (accountId: string, token?: string | null) =>
    apiFetch<AlertSummary[]>(`/accounts/${accountId}/alerts`, {
      token,
      responseSchema: z.array(AlertSummarySchema),
    }),
  riskPolicy: (accountId: string, token?: string | null) =>
    apiFetch<RiskPolicy>(`/accounts/${accountId}/risk-policy`, {
      token,
      responseSchema: RiskPolicySchema,
    }),
  riskChecks: (
    accountId: string,
    token?: string | null,
    connectedFinancialAccountId?: string | null,
  ) =>
    apiFetch<RiskCheck[]>(
      `/accounts/${accountId}/risk-checks${connectedAccountQuery(
        connectedFinancialAccountId,
      )}`,
      { token, responseSchema: z.array(RiskCheckSchema) },
    ),
  riskOverrides: (accountId: string, token?: string | null) =>
    apiFetch<RiskOverride[]>(`/accounts/${accountId}/risk-overrides`, {
      token,
      responseSchema: z.array(RiskOverrideSchema),
    }),
  createRiskOverride: (
    accountId: string,
    body: CreateRiskOverrideRequest,
    token?: string | null,
  ) =>
    apiFetch<RiskOverride>(`/accounts/${accountId}/risk-overrides`, {
      method: "POST",
      token,
      body,
      responseSchema: RiskOverrideSchema,
    }),
  providerRequests: (accountId: string, token?: string | null) =>
    apiFetch<ProviderRequest[]>(`/accounts/${accountId}/provider-requests`, {
      token,
      responseSchema: z.array(ProviderRequestSchema),
    }),
  settings: (accountId: string, token?: string | null) =>
    apiFetch<AccountSettings>(`/accounts/${accountId}/settings`, {
      token,
      responseSchema: AccountSettingsSchema,
    }),
  supportedStrategySymbols: (accountId: string, token?: string | null) =>
    apiFetch<SupportedStrategySymbols>(
      `/accounts/${accountId}/supported-strategy-symbols`,
      { token, responseSchema: SupportedStrategySymbolsSchema },
    ),
  updateSupportedStrategySymbols: (
    accountId: string,
    body: { symbols: string[] },
    token?: string | null,
  ) =>
    apiFetch<SupportedStrategySymbols>(
      `/accounts/${accountId}/supported-strategy-symbols`,
      {
        method: "PATCH",
        token,
        body,
        responseSchema: SupportedStrategySymbolsSchema,
      },
    ),
  retentionPolicy: (accountId: string, token?: string | null) =>
    apiFetch<RetentionPolicy>(`/accounts/${accountId}/retention-policy`, {
      token,
      responseSchema: RetentionPolicySchema,
    }),
  releaseGates: (accountId: string, token?: string | null) =>
    apiFetch<ReleaseGateReadiness>(`/accounts/${accountId}/release-gates`, {
      token,
      responseSchema: ReleaseGateReadinessResponseSchema,
    }),
  signOffReleaseGates: (
    accountId: string,
    body: ReleaseGateSignoff,
    token?: string | null,
  ) =>
    apiFetch<ReleaseGateReadiness>(
      `/accounts/${accountId}/release-gates/sign-off`,
      {
        method: "POST",
        token,
        body,
        responseSchema: ReleaseGateReadinessResponseSchema,
      },
    ),
  strategies: (accountId: string, token?: string | null) =>
    apiFetch<StrategyVersion[]>(`/accounts/${accountId}/strategies`, {
      token,
      responseSchema: z.array(StrategyVersionSchema),
    }),
  strategyConfidenceHistory: (
    accountId: string,
    strategyId: string,
    token?: string | null,
  ) =>
    apiFetch<StrategyEvidenceAssessment[]>(
      `/accounts/${encodeURIComponent(accountId)}/strategies/${encodeURIComponent(strategyId)}/confidence-history`,
      { token, responseSchema: z.array(StrategyEvidenceAssessmentSchema) },
    ),
  createStrategy: (accountId: string, body: JsonValue, token?: string | null) =>
    apiFetch<StrategyVersion>(`/accounts/${accountId}/strategies`, {
      method: "POST",
      token,
      body,
      responseSchema: StrategyVersionSchema,
    }),
  strategyPolicy: (
    accountId: string,
    strategyId: string,
    token?: string | null,
  ) =>
    apiFetch<StrategyPolicy>(
      `/accounts/${accountId}/strategies/${strategyId}/policy`,
      { token, responseSchema: StrategyPolicySchema },
    ),
  updateStrategyDraft: (
    accountId: string,
    strategyId: string,
    body: UpdateStrategyDraftRequest,
    token?: string | null,
  ) =>
    apiFetch<StrategyPolicy>(
      `/accounts/${encodeURIComponent(accountId)}/strategies/${encodeURIComponent(strategyId)}/draft`,
      { method: "PATCH", token, body, responseSchema: StrategyPolicySchema },
    ),
  updateStrategyPolicy: (
    accountId: string,
    strategyId: string,
    body: StrategyPolicyRevisionRequest,
    token?: string | null,
  ) =>
    apiFetch<StrategyPolicy>(
      `/accounts/${accountId}/strategies/${strategyId}/policy`,
      { method: "PATCH", token, body, responseSchema: StrategyPolicySchema },
    ),
  updateStrategyLifecycle: (
    accountId: string,
    strategyId: string,
    body: StrategyLifecycleTransitionRequest,
    token?: string | null,
  ) =>
    apiFetch<StrategyPolicy>(
      `/accounts/${accountId}/strategies/${strategyId}/lifecycle`,
      { method: "PATCH", token, body, responseSchema: StrategyPolicySchema },
    ),
  strategyPolicyHistory: (
    accountId: string,
    strategyId: string,
    token?: string | null,
  ) =>
    apiFetch<StrategyPolicy["approvalHistory"]>(
      `/accounts/${accountId}/strategies/${strategyId}/policy/history`,
      { token, responseSchema: StrategyPolicySchema.shape.approvalHistory },
    ),
  backtests: (accountId: string, token?: string | null) =>
    apiFetch<BacktestResult[]>(`/accounts/${accountId}/backtests`, {
      token,
      responseSchema: z.array(BacktestResultSchema),
    }),
  createBacktest: (
    accountId: string,
    body: CreateBacktestRequest,
    token?: string | null,
  ) =>
    apiFetch<BacktestResult>(
      `/accounts/${encodeURIComponent(accountId)}/backtests`,
      {
        method: "POST",
        token,
        body,
        responseSchema: BacktestResultSchema,
      },
    ),
  backtestTrades: (
    accountId: string,
    backtestId: string,
    token?: string | null,
  ) =>
    apiFetch<BacktestTrade[]>(
      `/accounts/${accountId}/backtests/${backtestId}/trades`,
      { token, responseSchema: z.array(BacktestTradeSchema) },
    ),
  backtestEquityCurve: (
    accountId: string,
    backtestId: string,
    token?: string | null,
  ) =>
    apiFetch<BacktestEquityCurvePoint[]>(
      `/accounts/${accountId}/backtests/${backtestId}/equity-curve`,
      { token, responseSchema: z.array(BacktestEquityCurvePointSchema) },
    ),
  comparisons: (accountId: string, token?: string | null) =>
    apiFetch<StrategyComparisonItem[]>(
      `/accounts/${accountId}/strategy-comparisons`,
      { token, responseSchema: z.array(StrategyComparisonItemSchema) },
    ),
  decision: (
    accountId: string,
    strategyId: string,
    token?: string | null,
    connectedFinancialAccountId?: string | null,
  ) =>
    apiFetch<Decision>(
      `/accounts/${accountId}/strategies/${strategyId}/decision/current${connectedAccountQuery(
        connectedFinancialAccountId,
      )}`,
      { token, responseSchema: DecisionSchema },
    ),
  tradeCalls: (accountId: string, token?: string | null) =>
    apiFetch<TradeCall[]>(`/accounts/${accountId}/trade-calls`, {
      token,
      responseSchema: z.array(TradeCallSchema),
    }),
  orderPreview: (
    accountId: string,
    strategyId: string,
    token?: string | null,
    connectedFinancialAccountId?: string | null,
  ) =>
    apiFetch<PaperOrderPreview>(
      `/accounts/${accountId}/strategies/${strategyId}/order-preview${connectedAccountQuery(
        connectedFinancialAccountId,
      )}`,
      { method: "POST", token, responseSchema: PaperOrderPreviewSchema },
    ),
  paperOrders: (accountId: string, token?: string | null) =>
    apiFetch<PaperOrder[]>(`/accounts/${accountId}/paper-orders`, {
      token,
      responseSchema: z.array(PaperOrderSchema),
    }),
  paperOrderRecoveries: (accountId: string, token?: string | null) =>
    apiFetch<PaperOrderRecovery[]>(
      `/accounts/${accountId}/paper-order-recoveries`,
      { token, responseSchema: z.array(PaperOrderRecoverySchema) },
    ),
  executionControls: (accountId: string, token?: string | null) =>
    apiFetch<ExecutionControls>(`/accounts/${accountId}/execution-controls`, {
      token,
      responseSchema: ExecutionControlsSchema,
    }),
  manualPaperOrder: (
    accountId: string,
    body: ManualPaperOrderRequest,
    token?: string | null,
  ) =>
    apiFetch<PaperOrder>(
      `/accounts/${accountId}/execution-controls/manual-orders`,
      { method: "POST", token, body, responseSchema: PaperOrderSchema },
    ),
  cancelPaperOrder: (
    accountId: string,
    paperOrderId: string,
    body: PaperOrderActionRequest,
    token?: string | null,
  ) =>
    apiFetch<PaperOrder>(
      `/accounts/${accountId}/paper-orders/${paperOrderId}/cancel`,
      { method: "POST", token, body, responseSchema: PaperOrderSchema },
    ),
  replacePaperOrder: (
    accountId: string,
    paperOrderId: string,
    body: PaperOrderReplaceRequest,
    token?: string | null,
  ) =>
    apiFetch<PaperOrder>(
      `/accounts/${accountId}/paper-orders/${paperOrderId}/replace`,
      { method: "POST", token, body, responseSchema: PaperOrderSchema },
    ),
  retryPaperOrderRecovery: (
    accountId: string,
    recoveryId: string,
    body: PaperOrderActionRequest,
    token?: string | null,
  ) =>
    apiFetch<PaperOrderRecovery>(
      `/accounts/${accountId}/paper-order-recoveries/${recoveryId}/retry`,
      { method: "POST", token, body, responseSchema: PaperOrderRecoverySchema },
    ),
  confirmPaperOrderRecovery: (
    accountId: string,
    recoveryId: string,
    body: PaperOrderActionRequest,
    token?: string | null,
  ) =>
    apiFetch<PaperOrderRecovery>(
      `/accounts/${accountId}/paper-order-recoveries/${recoveryId}/confirm`,
      { method: "POST", token, body, responseSchema: PaperOrderRecoverySchema },
    ),
  cancelPaperOrderRecovery: (
    accountId: string,
    recoveryId: string,
    body: PaperOrderActionRequest,
    token?: string | null,
  ) =>
    apiFetch<PaperOrderRecovery>(
      `/accounts/${accountId}/paper-order-recoveries/${recoveryId}/cancel`,
      { method: "POST", token, body, responseSchema: PaperOrderRecoverySchema },
    ),
  resolvePaperOrderRecovery: (
    accountId: string,
    recoveryId: string,
    body: PaperOrderActionRequest,
    token?: string | null,
  ) =>
    apiFetch<PaperOrderRecovery>(
      `/accounts/${accountId}/paper-order-recoveries/${recoveryId}/resolve`,
      { method: "POST", token, body, responseSchema: PaperOrderRecoverySchema },
    ),
  updateEmergencyStop: (
    accountId: string,
    body: EmergencyStopRequest,
    token?: string | null,
  ) =>
    apiFetch<ExecutionControls>(
      `/accounts/${accountId}/execution-controls/emergency-stop`,
      { method: "PATCH", token, body, responseSchema: ExecutionControlsSchema },
    ),
  auditEvents: (accountId: string, token?: string | null) =>
    apiFetch<AuditEvent[]>(`/accounts/${accountId}/audit-events`, {
      token,
      responseSchema: z.array(AuditEventSchema),
    }),
  pilotEnrollments: (accountId: string, token?: string | null) =>
    apiFetch<PilotEnrollment[]>(`/accounts/${accountId}/pilot-enrollment`, {
      token,
      responseSchema: z.array(PilotEnrollmentSchema),
    }),
};

export { apiBaseUrl };
