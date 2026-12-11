"use client";

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import type {
  AuditEvent as ApiAuditEvent,
  AuditEventAction,
  AuditEventObjectType,
  PilotEnrollment as ApiPilotEnrollment,
  AutomationCycle,
  BacktestResult,
  CreateBacktestRequest,
  BrokerCapability,
  BrokerCredential,
  BrokerCredentialValidation,
  BrokerIntegrationSetup,
  BrokerProvider,
  ConnectedFinancialAccountKind,
  Decision,
  EmergencyStopRequest,
  ExecutionControls,
  ManualPaperOrderRequest,
  PaperOrderActionRequest,
  PaperOrderReplaceRequest,
  JobStatus,
  PaperOrder,
  PriceHistory,
  PortfolioSnapshot,
  PerformanceAttribution,
  PredictionMarketCapability,
  CreatePredictionMarketRealOrderPreviewRequest,
  CreatePredictionMarketRealOrderSubmitRequest,
  CreatePredictionMarketRiskEvaluationRequest,
  CreatePredictionMarketSimulatedOrderPreviewRequest,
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
  PredictionMarketResearchConfidence,
  PredictionMarketSearchResponse,
  PredictionMarketSearchResult,
  PredictionMarketSimulatedOrderPreviewsResponse,
  PredictionMarketStatus,
  PredictionMarketStrategyIdeasResponse,
  PredictionMarketWatchlistResponse,
  ProviderRequestMetadata,
  PortfolioHolding,
  PortfolioOrder,
  ProfileType,
  RobinhoodCryptoAccountDiscoveryResponse,
  RobinhoodCryptoDiscoveredAccount,
  SchwabDiscoveredAccount,
  SchwabOAuthAccountDiscoveryResponse,
  SchwabOAuthStartResponse,
  SingleStockDecision,
  TwoStockDecision,
  StrategyConfidenceAssessment,
  StrategyLifecycleStatus,
  StrategyPolicy,
  StrategyPolicyRevisionRequest,
  StrategyRule,
  StrategyVersion,
  TradeCall,
  TradeCallRoleRecord,
  UpdateBrokerCredentialRequest,
  UpdatePredictionMarketWatchlistItemRequest,
  UpdateStrategyDraftRequest,
} from "@stakes/contracts";
import { LoginScreen } from "../components/screens/LoginScreen";
import { ConfidenceHistory } from "../features/research/ConfidenceHistory";
import { StrategyDraftEditor } from "../features/research/StrategyDraftEditor";
import { DailyScanFeature } from "../features/recommendations/DailyScanFeature";
import { PlanDetailFeature } from "../features/recommendations/PlanDetailFeature";
import { HoldingsReviewFeature } from "../features/recommendations/HoldingsReviewFeature";
import { formatTimestamp } from "../features/recommendations/recommendationPresentation";
import {
  formatRewardRiskMultiple,
  formatTradeCallRiskReward,
} from "../lib/tradeCallPresentation";
import {
  accountOnboardingVisibilityMessage,
  accountOnboardingValidationFailure,
  canRestartAccountOnboarding,
  canCloseAccountOnboarding,
  idleAccountOnboardingValidation,
  pendingAccountOnboardingValidation,
  safeAccountOnboardingError,
  safeBrokerSyncError,
  accountOnboardingVisibilityState,
  syncedAccountOnboardingValidation,
  unsyncedAccountOnboardingValidation,
  validateAccountOnboardingRoute,
  type AccountOnboardingValidationState,
} from "../features/accounts/accountOnboarding";
import { PortfolioSnapshotsScreen as PortfolioSnapshotsFeature } from "../features/portfolio/PortfolioSnapshotsScreen";
import {
  portfolioService,
  clearRemovedBrokerCredentialEditor,
  canManageBrokerCredentialLifecycle,
  getBrokerCredentialEditorKey,
  reconcileBrokerCredentialRemoval,
  reconcileBrokerCredentialUpdate,
} from "../features/portfolio/portfolioService";
import {
  idleRequestState,
  isRequestPending,
  pendingRequestState,
  type RequestState,
} from "../features/shared/requestState";
import { getWorkflowReadinessSummary } from "../features/shared/workflowReadiness";
import {
  getAllocationPct,
  getTradeDeskAllocationBySymbol,
  getTradeDeskEnvironmentLabel,
  getTradeDeskOrderSource,
  getTradeDeskSnapshotCoverage,
} from "../lib/tradeDesk";
import {
  backtestMovingAverageWindows,
  formatBenchmarkDelta,
} from "../lib/backtestPresentation";
import {
  pilotEnrollmentLoadFailed,
  pilotEnrollmentLoadSucceeded,
} from "../lib/pilotEnrollmentState";
import {
  appendAutomationCyclePage,
  automationCycleHistoryStatus,
} from "../lib/automationCycleHistory";
import {
  createAuthSessionHydrationCoordinator,
  invalidateActiveAccountSwitches,
  isCurrentAuthSessionGeneration,
  isHydratedAuthUser,
  isResolvedActiveAccountContext,
  mayStartAuthSessionHydration,
  resolveActiveAccountId,
  shouldEndAuthSessionRestore,
  shouldHydrateAuthSessionEvent,
  shouldApplyActiveAccountSwitchResponse,
  shouldKeepLoadedAccountOnRefreshFailure,
  type AuthSessionHydrationCoordinator,
} from "../lib/activeAccountContext";
import {
  createScopedRequestCache,
  type ScopedRequestCache,
} from "../lib/scopedRequestCache";
import {
  WorkflowReadinessStepper,
  type WorkflowReadinessStepperItem,
} from "../components/WorkflowReadinessStepper";
import {
  type AccountSettings,
  type AlertSummary,
  type BacktestEquityCurvePoint,
  type BacktestTrade,
  type ConnectedAccountSummary,
  type PlatformAccountView,
  type PredictionMarketSearchParams,
  type ProviderRequest,
  type ReleaseGateReadiness,
  type RetentionPolicy,
  type RiskCheck,
  type RiskPolicy,
  type SupportedStrategySymbols,
  type UserProfile,
  ApiRequestError,
  stakesApi,
} from "../lib/api";
import {
  decisionPriceHistoryRange,
  marketDateOnly,
  paperOrderPriceHistoryRange,
  type PriceHistoryPeriod,
  type PriceHistoryRange,
} from "../lib/priceHistory";
import { getAuthRedirectUrl, getSupabaseClient } from "../lib/supabase";
import {
  LineChart,
  AreaChart,
  CandlestickChart,
  ChartSymbolSelector,
  HistogramChart,
  MultiLineChart,
  PriceHistoryPeriodSelector,
  type Time,
} from "../components/charts";
import { getThemeColor } from "../components/charts/theme";

type ScreenId =
  | "login"
  | "admin-profile"
  | "regular-profile"
  | "account-dashboard"
  | "connected-accounts"
  | "portfolio-snapshots"
  | "research-management"
  | "prediction-markets"
  | "execution-management"
  | "operations-management"
  | "ai-foundry"
  | "strategy-builder"
  | "strategy-registry"
  | "strategy-detail"
  | "decision-workspace"
  | "decision-detail"
  | "trade-call-dashboard"
  | "confidence-center"
  | "backtest-lab"
  | "backtest-detail"
  | "leaderboard"
  | "daily-scan"
  | "plan-detail"
  | "holdings-review"
  | "paper-deployments"
  | "order-preview"
  | "order-approval"
  | "paper-orders"
  | "paper-order-detail"
  | "risk-guardrails"
  | "audit-health"
  | "provider-requests"
  | "settings-retention";

type ScreenTemplate = {
  id: ScreenId;
  label: string;
  group: "Access" | "Portfolio" | "Research" | "Execution" | "Operations";
};

type NavigationGroup = Exclude<ScreenTemplate["group"], "Access">;

const navigationGroupOrder: NavigationGroup[] = [
  "Portfolio",
  "Research",
  "Execution",
  "Operations",
];

const navigationJourney: Record<
  NavigationGroup,
  { description: string; phase: string; step: string }
> = {
  Portfolio: {
    description: "Confirm account health, holdings, cash, and readiness.",
    phase: "Assess",
    step: "01",
  },
  Research: {
    description: "Design, validate, and compare strategy candidates.",
    phase: "Design",
    step: "02",
  },
  Execution: {
    description: "Preview gates, approve intent, and track paper orders.",
    phase: "Execute",
    step: "03",
  },
  Operations: {
    description: "Monitor risk, audit evidence, providers, and retention.",
    phase: "Control",
    step: "04",
  },
};

type AllocationDriftItem = {
  symbol: string;
  currentAllocationPct: number;
  targetAllocationPct: number;
  driftPct: number;
};

type ConnectedAccount = {
  id: string;
  platformAccountId: string;
  provider: "Alpaca" | "Manual CSV" | "Charles Schwab" | "Robinhood Crypto";
  nickname: string;
  kind: ConnectedFinancialAccountKind;
  equity: number;
  cash: number;
  buyingPower: number;
  pnl: number;
  freshness: "fresh" | "stale" | "incomplete" | "missing";
  reconciliationStatus: "reconciled" | "unreconciled";
  syncStatus: "synced" | "needs_sync";
  requestMetadata: ProviderRequestMetadata[];
  providerAccountId?: string | null;
  capabilities?: string[];
  lastAttemptedRefreshAt?: string | null;
  lastSuccessfulRefreshAt?: string | null;
  syncError?: string | null;
  positions: Position[];
};

type Position = {
  symbol: string;
  quantity: number;
  marketValue: number;
  dayChange: string;
};

type AlpacaBrokerCredentialInput = {
  environment: "paper" | "live";
  nickname: string;
  apiKey: string;
  apiSecret: string;
  isDefault: boolean;
};

type SchwabOAuthStartInput = {
  appKey: string;
  redirectUri: string;
};

type SchwabOAuthDiscoveryInput = {
  appKey: string;
  appSecret: string;
  code: string;
  redirectUri: string;
  state: string;
};

type SchwabOAuthDiscoveredAccountInput = {
  accountHash: string;
  nickname?: string | null;
};

type SchwabOAuthConnectDiscoveredInput = {
  nickname: string;
  oauthExchangeToken: string;
  accounts: SchwabOAuthDiscoveredAccountInput[];
  defaultAccountHash?: string | null;
};

type SchwabDiscoveredAccountSelection = SchwabDiscoveredAccount & {
  selected: boolean;
  nickname: string;
};

type RobinhoodBrokerCredentialInput = {
  nickname: string;
  apiKey: string;
  base64PrivateKey: string;
  accountNumber: string;
  isDefault: boolean;
};

type RobinhoodCryptoDiscoveryInput = {
  apiKey: string;
  base64PrivateKey: string;
};

type RobinhoodCryptoDiscoveredAccountInput = {
  accountNumber: string;
  nickname?: string | null;
};

type RobinhoodCryptoConnectDiscoveredInput = {
  nickname: string;
  apiKey: string;
  base64PrivateKey: string;
  accounts: RobinhoodCryptoDiscoveredAccountInput[];
  defaultAccountNumber?: string | null;
};

type RobinhoodCryptoAccountSelection = RobinhoodCryptoDiscoveredAccount & {
  selected: boolean;
  nickname: string;
};

type BrokerAccountOverlayStep =
  "provider" | "safety" | "credentials" | "activate";

type Strategy = StrategyVersion & {
  owner: string;
  backtests: number;
  deployments: number;
};

type SingleStockBuilderInput = {
  name: string;
  symbol: string;
  source: "AI_GENERATED" | "MANUAL";
  cashBufferPct: number;
  maxStockAllocationPct: number;
  entryMovingAverageDays: number;
  exitMovingAverageDays: number;
  rebalanceDriftThresholdPct: number;
  thesis: string;
  cadence: "long_term" | "daily" | "weekly";
  reviewDate: string | null;
  targetUnit: "price" | "portfolio_value";
  targetRangeMin: number | null;
  targetRangeMax: number | null;
  sentimentTriggers: string[];
  conditionTriggers: string[];
  positionSizePct: number;
  exitPlan: string[];
};

type TwoStockBuilderInput = {
  name: string;
  primarySymbol: string;
  secondarySymbol: string;
  source: "AI_GENERATED" | "MANUAL";
  cashBufferPct: number;
  primaryStockAllocationPct: number;
  secondaryStockAllocationPct: number;
  targetCashAllocationPct: number;
  relativeStrengthLookbackDays: number;
  cashDefenseMovingAverageDays: number;
  rebalanceDriftThresholdPct: number;
  thesis: string;
  cadence: "long_term" | "daily" | "weekly";
  reviewDate: string | null;
  targetUnit: "price" | "portfolio_value";
  targetRangeMin: number | null;
  targetRangeMax: number | null;
  sentimentTriggers: string[];
  conditionTriggers: string[];
  exitPlan: string[];
};

type Backtest = {
  id: string;
  platformAccountId: string;
  strategyId: string;
  strategyName: string;
  status: JobStatus;
  startDate: string;
  endDate: string;
  totalReturn: string;
  annualizedReturn: string;
  sharpe: string;
  maxDrawdown: string;
  turnover: string;
  volatility: string;
  fees: string;
  slippage: string;
  universe: string;
  assumptions: string[];
  limitations: string[];
  failureCases: string[];
  benchmarkDelta: string;
  benchmarkReturnPct?: number | null;
  benchmarkDeltaPct?: number | null;
  targetStockAllocationPct?: number;
  strategyDefinition?: Record<string, unknown>;
  timeInCash: string;
  decisionCounts: string;
  barCount: number;
  inputHash: string;
  requestId: string;
  marketDataSnapshot?: BacktestResult["marketDataSnapshot"];
  marketDataSnapshotId?: string | null;
  marketDataContentHash?: string | null;
  marketDataRetentionDays?: number | null;
  marketDataSeries?: string;
  missingDataFlags: string[];
  warning: string;
};

type ComparisonSort =
  | "totalReturnPct"
  | "maxDrawdownPct"
  | "turnoverPct"
  | "timeInCashPct"
  | "confidenceScore";

type StrategyComparison = {
  rank: number;
  backtest: Backtest;
  strategy?: Strategy;
  confidenceScore: number;
  confidenceLabel: StrategyConfidenceAssessment["label"];
  warnings: string[];
};

const backtestHistoryRefreshKey = (backtests: Backtest[]) =>
  backtests
    .map(({ id, status }) => `${id}:${status}`)
    .sort()
    .join("|");

type PaperOrderRow = {
  clientOrderId: string;
  symbol: string;
  side: "buy" | "sell";
  notional: string;
  status: "accepted" | "filled" | "partially_filled" | "rejected" | "cancelled";
  filledQuantity: string;
  averageFillPrice: string;
  approverUserId: string;
  submittedAt: string;
  reconciledAt: string | null;
  paperOrderId: string;
  strategyId: string;
  strategyVersionId: string;
  decisionId: string;
  previewId: string;
  confidenceId: string;
  connectedFinancialAccountId: string;
  providerRequestMetadata: ProviderRequestMetadata[];
};

type Deployment = {
  id: string;
  platformAccountId: string;
  strategyVersionId: string;
  strategyName: string;
  strategyVersion: string;
  connectedAccountName: string;
  connectedFinancialAccountId: string | null;
  allocation: string;
  environment: "paper" | "live";
  mode: "supervised" | "automatic";
  schedule: string;
  status: "running" | "paused" | "ready";
  caps: {
    maxNotionalPerOrder: number;
    maxDailyNotional: number;
    maxDailyOrders: number;
  };
  approvedByUserId: string | null;
  drift: string;
  lastRun: string;
  nextRun: string;
  previewStatus: "approved" | "rejected";
  previewSide: "buy" | "sell" | "none";
  estimatedCashImpact: string;
  projectedCashAllocation: string;
  gateSummary: string;
  rejectionReasons: string[];
  paperOrders: PaperOrderRow[];
};

type AuditEvent = {
  auditEventId: string;
  platformAccountId: string;
  actorType: "user" | "system" | "provider";
  actorId: string;
  action: AuditEventAction;
  objectType: AuditEventObjectType;
  objectId: string;
  outcome: "succeeded" | "blocked" | "failed";
  reasonCodes: string[];
  reason?: string | null;
  evidenceFingerprint?: string | null;
  idempotencyKey?: string;
  requestId?: string;
  occurredAt: string;
};

type PilotEnrollment = ApiPilotEnrollment;

type Job = {
  id: string;
  platformAccountId: string;
  name: string;
  status: JobStatus;
  updatedAt: string;
  progressPct?: number;
  logLines?: string[];
  resultSummary?: Record<string, string>;
};

type WorkflowReadinessItem = WorkflowReadinessStepperItem<ScreenId>;

const progressResourceCacheMaxAgeMs = 15_000;

type ExecutionPreflightGate = {
  id: string;
  label: string;
  description: string;
  status: WorkflowReadinessItem["status"];
  statusLabel: string;
  targetScreen: ScreenId;
  actionLabel: string;
};

type OperationsAttentionItem = {
  id: string;
  label: string;
  description: string;
  status: WorkflowReadinessItem["status"];
  statusLabel: string;
  targetScreen: ScreenId;
  actionLabel: string;
};

const screenTemplates: ScreenTemplate[] = [
  {
    id: "login",
    label: "Login",
    group: "Access",
  },
  {
    id: "admin-profile",
    label: "Admin Profile",
    group: "Access",
  },
  {
    id: "regular-profile",
    label: "Regular User Profile",
    group: "Access",
  },
  {
    id: "account-dashboard",
    label: "Portfolio Management",
    group: "Portfolio",
  },
  {
    id: "connected-accounts",
    label: "Connected Accounts",
    group: "Portfolio",
  },
  {
    id: "portfolio-snapshots",
    label: "Portfolio Snapshots",
    group: "Portfolio",
  },
  {
    id: "holdings-review",
    label: "Holdings Review",
    group: "Portfolio",
  },
  {
    id: "research-management",
    label: "Research Management",
    group: "Research",
  },
  {
    id: "prediction-markets",
    label: "Prediction Markets",
    group: "Research",
  },
  {
    id: "strategy-builder",
    label: "Strategy Builder",
    group: "Research",
  },
  {
    id: "strategy-registry",
    label: "Strategy Registry",
    group: "Research",
  },
  {
    id: "strategy-detail",
    label: "Strategy Detail",
    group: "Research",
  },
  {
    id: "decision-workspace",
    label: "Decision Workspace",
    group: "Research",
  },
  {
    id: "decision-detail",
    label: "Decision Detail",
    group: "Research",
  },
  {
    id: "trade-call-dashboard",
    label: "Trade Call Dashboard",
    group: "Research",
  },
  {
    id: "confidence-center",
    label: "Confidence Center",
    group: "Research",
  },
  {
    id: "backtest-lab",
    label: "Backtest Lab",
    group: "Research",
  },
  {
    id: "backtest-detail",
    label: "Backtest Detail",
    group: "Research",
  },
  {
    id: "leaderboard",
    label: "Leaderboard",
    group: "Research",
  },
  {
    id: "daily-scan",
    label: "Daily Scan",
    group: "Research",
  },
  {
    id: "plan-detail",
    label: "Trade Plan Detail",
    group: "Research",
  },
  {
    id: "execution-management",
    label: "Execution Management",
    group: "Execution",
  },
  {
    id: "paper-deployments",
    label: "Paper Deployments",
    group: "Execution",
  },
  {
    id: "order-preview",
    label: "Order Preview",
    group: "Execution",
  },
  {
    id: "order-approval",
    label: "Order Approval",
    group: "Execution",
  },
  {
    id: "paper-orders",
    label: "Paper Orders",
    group: "Execution",
  },
  {
    id: "paper-order-detail",
    label: "Paper Order Detail",
    group: "Execution",
  },
  {
    id: "operations-management",
    label: "Operations Management",
    group: "Operations",
  },
  {
    id: "risk-guardrails",
    label: "Risk Guardrails",
    group: "Operations",
  },
  {
    id: "audit-health",
    label: "Audit Health",
    group: "Operations",
  },
  {
    id: "provider-requests",
    label: "Provider Requests",
    group: "Operations",
  },
  {
    id: "settings-retention",
    label: "Settings & Retention",
    group: "Operations",
  },
];

const platformAccounts: PlatformAccountView[] = [
  {
    id: "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
    name: "Internal Strategy Lab",
    status: "active",
    defaultCurrency: "USD",
    createdAt: "2026-01-18T14:30:00.000Z",
    allowedAssetClasses: ["US equities", "ETFs", "cash"],
    featureFlags: ["AI proposals", "Backtesting", "Paper deployment"],
    riskLimits: {
      maxStrategyAllocation: "10%",
      maxSinglePosition: "10%",
      minCashBuffer: "5%",
    },
    memberCount: 4,
    killSwitch: "inactive",
  },
  {
    id: "7e15af42-8e5c-471f-bb25-8ef38cdd6887",
    name: "ETF Rotation Desk",
    status: "active",
    defaultCurrency: "USD",
    createdAt: "2026-02-03T16:15:00.000Z",
    allowedAssetClasses: ["ETFs", "treasury ETFs", "cash"],
    featureFlags: ["AI proposals", "Backtesting"],
    riskLimits: {
      maxStrategyAllocation: "10%",
      maxSinglePosition: "15%",
      minCashBuffer: "8%",
    },
    memberCount: 2,
    killSwitch: "armed",
  },
];

const profiles: Record<ProfileType, UserProfile> = {
  admin: {
    userId: "usr-admin",
    email: "admin@stakes.example.com",
    displayName: "Admin Operator",
    profileType: "admin",
    status: "active",
    assignedPlatformAccountId: null,
    accessiblePlatformAccountIds: platformAccounts.map((account) => account.id),
    allowedActions: ["Switch account context", "Manage settings"],
    restrictedActions: ["Submit live-money orders"],
    lastLoginAt: "2026-05-10T13:42:00.000Z",
    activePlatformAccountId: null,
  },
  regular_user: {
    userId: "usr-analyst",
    email: "analyst@stakes.example.com",
    displayName: "Strategy Analyst",
    profileType: "regular_user",
    status: "active",
    assignedPlatformAccountId: platformAccounts[0]?.id ?? null,
    accessiblePlatformAccountIds: [platformAccounts[0]?.id ?? ""],
    allowedActions: ["View assigned account", "Run backtests"],
    restrictedActions: ["Switch account context", "Manage settings"],
    lastLoginAt: "2026-05-10T12:05:00.000Z",
    activePlatformAccountId: platformAccounts[0]?.id ?? null,
  },
};

const createPortfolioRequestMetadata = (
  connectedFinancialAccountId: string,
): ProviderRequestMetadata[] => [
  {
    provider: "ALPACA",
    providerEnvironment: "paper",
    requestId: `alpaca-account-paper-${connectedFinancialAccountId}`,
    endpoint: "/v2/account",
    requestedAt: "2026-05-13T15:20:00Z",
    rawPayloadStored: false,
    source: "provider",
  },
  {
    provider: "ALPACA",
    providerEnvironment: "paper",
    requestId: `alpaca-positions-paper-${connectedFinancialAccountId}`,
    endpoint: "/v2/positions",
    requestedAt: "2026-05-13T15:20:00Z",
    rawPayloadStored: false,
    source: "provider",
  },
];

const connectedAccounts: ConnectedAccount[] = [
  {
    id: "cfa-paper-lab",
    platformAccountId: platformAccounts[0]?.id ?? "",
    provider: "Alpaca",
    nickname: "Lab Alpaca Paper",
    kind: "paper",
    equity: 248620,
    cash: 53400,
    buyingPower: 106800,
    pnl: 4280,
    freshness: "fresh",
    reconciliationStatus: "reconciled",
    syncStatus: "synced",
    requestMetadata: createPortfolioRequestMetadata("cfa-paper-lab"),
    positions: [
      {
        symbol: "SPY",
        quantity: 210,
        marketValue: 105420,
        dayChange: "+0.8%",
      },
      {
        symbol: "TLT",
        quantity: 540,
        marketValue: 49260,
        dayChange: "-0.3%",
      },
      {
        symbol: "GLD",
        quantity: 150,
        marketValue: 40540,
        dayChange: "+0.4%",
      },
    ],
  },
  {
    id: "cfa-live-readonly",
    platformAccountId: platformAccounts[0]?.id ?? "",
    provider: "Alpaca",
    nickname: "Read-only Live Mirror",
    kind: "live_read_only",
    equity: 124500,
    cash: 32100,
    buyingPower: 0,
    pnl: -760,
    freshness: "stale",
    reconciliationStatus: "reconciled",
    syncStatus: "needs_sync",
    requestMetadata: createPortfolioRequestMetadata("cfa-live-readonly"),
    positions: [
      {
        symbol: "VTI",
        quantity: 340,
        marketValue: 83640,
        dayChange: "-0.1%",
      },
      {
        symbol: "BIL",
        quantity: 88,
        marketValue: 8760,
        dayChange: "+0.0%",
      },
    ],
  },
  {
    id: "cfa-etf-paper",
    platformAccountId: platformAccounts[1]?.id ?? "",
    provider: "Alpaca",
    nickname: "ETF Desk Paper",
    kind: "paper",
    equity: 180250,
    cash: 44750,
    buyingPower: 89500,
    pnl: 1930,
    freshness: "fresh",
    reconciliationStatus: "reconciled",
    syncStatus: "synced",
    requestMetadata: createPortfolioRequestMetadata("cfa-etf-paper"),
    positions: [
      {
        symbol: "QQQ",
        quantity: 120,
        marketValue: 56520,
        dayChange: "+1.1%",
      },
      {
        symbol: "IWM",
        quantity: 230,
        marketValue: 47720,
        dayChange: "+0.5%",
      },
      {
        symbol: "SHY",
        quantity: 380,
        marketValue: 31260,
        dayChange: "+0.0%",
      },
    ],
  },
];

const getConfidenceLabel = (
  score: number,
): StrategyConfidenceAssessment["label"] => {
  if (score >= 85) {
    return "VERY_HIGH";
  }
  if (score >= 70) {
    return "HIGH";
  }
  if (score >= 40) {
    return "MEDIUM";
  }
  return "LOW";
};

const createLatestConfidence = ({
  platformAccountId,
  strategyId,
  strategyVersionId,
  source,
}: {
  platformAccountId: string;
  strategyId: string;
  strategyVersionId: string;
  source: Strategy["source"];
}): StrategyConfidenceAssessment => {
  const score = source === "AI_GENERATED" ? 55 : 60;
  return {
    confidenceId: `conf-${strategyVersionId}-system-validation`,
    platformAccountId,
    strategyId,
    strategyVersionId,
    score,
    label: getConfidenceLabel(score),
    status: "validated",
    source: "SYSTEM_VALIDATION",
    reasonCodes: [
      "RULE_SCHEMA_VALIDATED",
      "ASSET_VALIDATION_PASSED",
      "CASH_BUFFER_POLICY_PASSED",
    ],
    limitations: [
      "Backtest evidence pending",
      "Robustness evidence pending",
      "Paper-trading evidence pending",
    ],
    evidence: [
      {
        evidenceId: `ev-${strategyVersionId}-validation`,
        evidenceType: "validation_run",
        label: "Strategy validation completed",
        referenceId: `val-${strategyVersionId}`,
        createdAt: "2026-05-13T15:01:00Z",
      },
    ],
    assessedAt: "2026-05-13T15:01:00Z",
  };
};

const initialStrategies: Strategy[] = [
  {
    strategyId: "strat-aapl-cash",
    strategyVersionId: "strat-aapl-cash-v1",
    platformAccountId: platformAccounts[0]?.id ?? "",
    name: "AAPL vs Cash Momentum",
    version: "v1",
    strategyType: "single_stock_vs_cash",
    lifecycle: "approved",
    source: "AI_GENERATED",
    universeSymbols: ["AAPL", "CASH"],
    cashBufferPct: 5,
    maxStockAllocationPct: 95,
    targetStockAllocationPct: 95,
    targetCashAllocationPct: 5,
    entryRule: {
      ruleType: "trend_following",
      condition: "price_above_moving_average",
      movingAverageDays: 50,
      driftThresholdPct: null,
    },
    exitRule: {
      ruleType: "trend_following_exit",
      condition: "price_below_moving_average",
      movingAverageDays: 50,
      driftThresholdPct: null,
    },
    rebalanceRule: {
      ruleType: "rebalance",
      condition: "allocation_drift_exceeds_threshold",
      movingAverageDays: null,
      driftThresholdPct: 5,
    },
    riskRules: [
      "NO_MARGIN",
      "NO_SHORTING",
      "US_EQUITIES_AND_ETFS_ONLY",
      "CASH_BUFFER_REQUIRED",
    ],
    assetValidation: {
      provider: "ALPACA",
      providerAssetId: "alpaca-aapl",
      symbol: "AAPL",
      name: "Apple Inc.",
      assetClass: "us_equity",
      exchange: "NASDAQ",
      status: "validated",
      active: true,
      tradable: true,
      fractionalTradable: true,
      marginable: true,
      shortable: true,
      easyToBorrow: true,
      validatedAt: "2026-05-13T15:00:00Z",
      requestMetadata: {
        provider: "ALPACA",
        providerEnvironment: "paper",
        requestId: "alpaca-assets-paper-aapl",
        endpoint: "/v2/assets/AAPL",
        requestedAt: "2026-05-13T15:15:00Z",
        rawPayloadStored: false,
        source: "provider",
      },
      warnings: [],
    },
    latestConfidence: createLatestConfidence({
      platformAccountId: platformAccounts[0]?.id ?? "",
      strategyId: "strat-aapl-cash",
      strategyVersionId: "strat-aapl-cash-v1",
      source: "AI_GENERATED",
    }),
    versionImmutable: true,
    createdAt: "2026-05-13T15:00:00Z",
    owner: "Strategy Analyst",
    backtests: 0,
    deployments: 0,
  },
  {
    strategyId: "strat-aapl-msft-cash",
    strategyVersionId: "strat-aapl-msft-cash-v1",
    platformAccountId: platformAccounts[0]?.id ?? "",
    name: "AAPL MSFT Relative Strength",
    version: "v1",
    strategyType: "two_stock_relative_strength_vs_cash",
    lifecycle: "approved",
    source: "MANUAL",
    universeSymbols: ["AAPL", "MSFT", "CASH"],
    cashBufferPct: 5,
    targetStockAllocationsPct: [50, 45],
    targetCashAllocationPct: 5,
    switchRule: {
      ruleType: "relative_strength_switch",
      condition: "primary_relative_strength_above_secondary",
      movingAverageDays: null,
      lookbackDays: 63,
      driftThresholdPct: null,
    },
    cashDefenseRule: {
      ruleType: "cash_defense",
      condition: "cash_defense_price_below_moving_average",
      movingAverageDays: 100,
      lookbackDays: null,
      driftThresholdPct: null,
    },
    rebalanceRule: {
      ruleType: "rebalance",
      condition: "allocation_drift_exceeds_threshold",
      movingAverageDays: null,
      lookbackDays: null,
      driftThresholdPct: 5,
    },
    riskRules: [
      "NO_MARGIN",
      "NO_SHORTING",
      "US_EQUITIES_AND_ETFS_ONLY",
      "MAX_TWO_STOCKS_PLUS_CASH",
      "CASH_BUFFER_REQUIRED",
    ],
    assetValidations: [
      {
        provider: "ALPACA",
        providerAssetId: "alpaca-aapl",
        symbol: "AAPL",
        name: "Apple Inc.",
        assetClass: "us_equity",
        exchange: "NASDAQ",
        status: "validated",
        active: true,
        tradable: true,
        fractionalTradable: true,
        marginable: true,
        shortable: true,
        easyToBorrow: true,
        validatedAt: "2026-05-13T15:00:00Z",
        requestMetadata: {
          provider: "ALPACA",
          providerEnvironment: "paper",
          requestId: "alpaca-assets-paper-aapl",
          endpoint: "/v2/assets/AAPL",
          requestedAt: "2026-05-13T15:15:00Z",
          rawPayloadStored: false,
          source: "provider",
        },
        warnings: [],
      },
      {
        provider: "ALPACA",
        providerAssetId: "alpaca-msft",
        symbol: "MSFT",
        name: "Microsoft Corporation",
        assetClass: "us_equity",
        exchange: "NASDAQ",
        status: "validated",
        active: true,
        tradable: true,
        fractionalTradable: true,
        marginable: true,
        shortable: true,
        easyToBorrow: true,
        validatedAt: "2026-05-13T15:00:00Z",
        requestMetadata: {
          provider: "ALPACA",
          providerEnvironment: "paper",
          requestId: "alpaca-assets-paper-msft",
          endpoint: "/v2/assets/MSFT",
          requestedAt: "2026-05-13T15:15:00Z",
          rawPayloadStored: false,
          source: "provider",
        },
        warnings: [],
      },
    ],
    latestConfidence: createLatestConfidence({
      platformAccountId: platformAccounts[0]?.id ?? "",
      strategyId: "strat-aapl-msft-cash",
      strategyVersionId: "strat-aapl-msft-cash-v1",
      source: "MANUAL",
    }),
    versionImmutable: true,
    createdAt: "2026-05-13T15:00:00Z",
    owner: "Admin Operator",
    backtests: 0,
    deployments: 0,
  },
  {
    strategyId: "strat-spy-cash",
    strategyVersionId: "strat-spy-cash-v2",
    platformAccountId: platformAccounts[0]?.id ?? "",
    name: "SPY Cash Defense",
    version: "v2",
    strategyType: "single_stock_vs_cash",
    lifecycle: "approved",
    source: "MANUAL",
    universeSymbols: ["SPY", "CASH"],
    cashBufferPct: 10,
    maxStockAllocationPct: 90,
    targetStockAllocationPct: 90,
    targetCashAllocationPct: 10,
    entryRule: {
      ruleType: "trend_following",
      condition: "price_above_moving_average",
      movingAverageDays: 100,
      driftThresholdPct: null,
    },
    exitRule: {
      ruleType: "trend_following_exit",
      condition: "price_below_moving_average",
      movingAverageDays: 100,
      driftThresholdPct: null,
    },
    rebalanceRule: {
      ruleType: "rebalance",
      condition: "allocation_drift_exceeds_threshold",
      movingAverageDays: null,
      driftThresholdPct: 5,
    },
    riskRules: [
      "NO_MARGIN",
      "NO_SHORTING",
      "US_EQUITIES_AND_ETFS_ONLY",
      "CASH_BUFFER_REQUIRED",
    ],
    assetValidation: {
      provider: "ALPACA",
      providerAssetId: "alpaca-spy",
      symbol: "SPY",
      name: "SPDR S&P 500 ETF Trust",
      assetClass: "us_equity",
      exchange: "ARCA",
      status: "validated",
      active: true,
      tradable: true,
      fractionalTradable: true,
      marginable: true,
      shortable: true,
      easyToBorrow: true,
      validatedAt: "2026-05-13T15:00:00Z",
      requestMetadata: {
        provider: "ALPACA",
        providerEnvironment: "paper",
        requestId: "alpaca-assets-paper-spy",
        endpoint: "/v2/assets/SPY",
        requestedAt: "2026-05-13T15:15:00Z",
        rawPayloadStored: false,
        source: "provider",
      },
      warnings: [],
    },
    latestConfidence: createLatestConfidence({
      platformAccountId: platformAccounts[0]?.id ?? "",
      strategyId: "strat-spy-cash",
      strategyVersionId: "strat-spy-cash-v2",
      source: "MANUAL",
    }),
    versionImmutable: true,
    createdAt: "2026-05-13T15:00:00Z",
    owner: "Admin Operator",
    backtests: 4,
    deployments: 1,
  },
  {
    strategyId: "strat-qqq-cash",
    strategyVersionId: "strat-qqq-cash-v1",
    platformAccountId: platformAccounts[1]?.id ?? "",
    name: "QQQ vs Cash Trend",
    version: "v1",
    strategyType: "single_stock_vs_cash",
    lifecycle: "approved",
    source: "AI_GENERATED",
    universeSymbols: ["QQQ", "CASH"],
    cashBufferPct: 8,
    maxStockAllocationPct: 92,
    targetStockAllocationPct: 92,
    targetCashAllocationPct: 8,
    entryRule: {
      ruleType: "trend_following",
      condition: "price_above_moving_average",
      movingAverageDays: 50,
      driftThresholdPct: null,
    },
    exitRule: {
      ruleType: "trend_following_exit",
      condition: "price_below_moving_average",
      movingAverageDays: 50,
      driftThresholdPct: null,
    },
    rebalanceRule: {
      ruleType: "rebalance",
      condition: "allocation_drift_exceeds_threshold",
      movingAverageDays: null,
      driftThresholdPct: 5,
    },
    riskRules: [
      "NO_MARGIN",
      "NO_SHORTING",
      "US_EQUITIES_AND_ETFS_ONLY",
      "CASH_BUFFER_REQUIRED",
    ],
    assetValidation: {
      provider: "ALPACA",
      providerAssetId: "alpaca-qqq",
      symbol: "QQQ",
      name: "Invesco QQQ Trust",
      assetClass: "us_equity",
      exchange: "NASDAQ",
      status: "validated",
      active: true,
      tradable: true,
      fractionalTradable: true,
      marginable: true,
      shortable: true,
      easyToBorrow: true,
      validatedAt: "2026-05-13T15:00:00Z",
      requestMetadata: {
        provider: "ALPACA",
        providerEnvironment: "paper",
        requestId: "alpaca-assets-paper-qqq",
        endpoint: "/v2/assets/QQQ",
        requestedAt: "2026-05-13T15:15:00Z",
        rawPayloadStored: false,
        source: "provider",
      },
      warnings: [],
    },
    latestConfidence: createLatestConfidence({
      platformAccountId: platformAccounts[1]?.id ?? "",
      strategyId: "strat-qqq-cash",
      strategyVersionId: "strat-qqq-cash-v1",
      source: "AI_GENERATED",
    }),
    versionImmutable: true,
    createdAt: "2026-05-13T15:00:00Z",
    owner: "Admin Operator",
    backtests: 0,
    deployments: 0,
  },
];

const backtests: Backtest[] = [
  {
    id: "bt-001",
    platformAccountId: platformAccounts[0]?.id ?? "",
    strategyId: "strat-spy-cash",
    strategyName: "SPY Cash Defense v2",
    status: "completed",
    startDate: "2021-01-01",
    endDate: "2025-12-31",
    totalReturn: "+18.4%",
    annualizedReturn: "+11.2%",
    sharpe: "1.18",
    maxDrawdown: "-8.7%",
    turnover: "34%",
    volatility: "14.6%",
    fees: "0%",
    slippage: "0%",
    universe: "SPY + CASH",
    assumptions: ["95% stock allocation and 5% cash allocation"],
    limitations: ["Raw historical bars are not persisted"],
    failureCases: [],
    benchmarkDelta: "+3.2%",
    timeInCash: "16.7%",
    decisionCounts: "1 buy, 3 hold, 1 sell, 1 cash",
    barCount: 6,
    inputHash: "6a6e8ef8b8f2c764f51c7f5c4dbb00a0",
    requestId: "alpaca-bars-paper-spy-1day-all-20210101-20251231",
    missingDataFlags: [],
    warning: "Turnover within guardrail",
  },
  {
    id: "bt-002",
    platformAccountId: platformAccounts[0]?.id ?? "",
    strategyId: "strat-aapl-cash",
    strategyName: "AAPL vs Cash Momentum v1",
    status: "completed",
    startDate: "2021-01-01",
    endDate: "2025-12-31",
    totalReturn: "+9.6%",
    annualizedReturn: "+6.7%",
    sharpe: "0.94",
    maxDrawdown: "-4.1%",
    turnover: "12%",
    volatility: "11.8%",
    fees: "0%",
    slippage: "0%",
    universe: "AAPL + CASH",
    assumptions: ["95% stock allocation and 5% cash allocation"],
    limitations: ["Raw historical bars are not persisted"],
    failureCases: [],
    benchmarkDelta: "-1.4%",
    timeInCash: "16.7%",
    decisionCounts: "1 buy, 3 hold, 1 sell, 1 cash",
    barCount: 6,
    inputHash: "044b7428db044d9f7b62e4e4a986d2ff",
    requestId: "alpaca-bars-paper-aapl-1day-all-20210101-20251231",
    missingDataFlags: [],
    warning: "Paper eligible",
  },
  {
    id: "bt-003",
    platformAccountId: platformAccounts[1]?.id ?? "",
    strategyId: "strat-qqq-cash",
    strategyName: "QQQ vs Cash Trend v1",
    status: "running",
    startDate: "2021-01-01",
    endDate: "2025-12-31",
    totalReturn: "Pending",
    annualizedReturn: "Pending",
    sharpe: "Pending",
    maxDrawdown: "Pending",
    turnover: "Pending",
    volatility: "Pending",
    fees: "Pending",
    slippage: "Pending",
    universe: "QQQ + CASH",
    assumptions: [],
    limitations: [],
    failureCases: ["RUNNING"],
    benchmarkDelta: "Pending",
    timeInCash: "Pending",
    decisionCounts: "Pending",
    barCount: 0,
    inputHash: "pending",
    requestId: "alpaca-bars-paper-qqq-1day-all-20210101-20251231",
    missingDataFlags: ["RUNNING"],
    warning: "Worker running",
  },
];

const deployments: Deployment[] = [
  {
    id: "dep-001",
    platformAccountId: platformAccounts[0]?.id ?? "",
    strategyVersionId: "strat-spy-cash-v2",
    strategyName: "SPY Cash Defense",
    strategyVersion: "v2",
    connectedAccountName: "Lab Alpaca Paper",
    connectedFinancialAccountId: "cfa-paper-lab",
    allocation: "$50,000",
    environment: "paper",
    mode: "supervised",
    schedule: "daily market open",
    status: "running",
    caps: {
      maxNotionalPerOrder: 50_000,
      maxDailyNotional: 50_000,
      maxDailyOrders: 1,
    },
    approvedByUserId: "usr-admin",
    drift: "1.8%",
    lastRun: "2026-05-10 08:00",
    nextRun: "2026-05-11 08:00",
    previewStatus: "rejected",
    previewSide: "buy",
    estimatedCashImpact: "$236,189",
    projectedCashAllocation: "0.0%",
    gateSummary: "5 passed, 1 blocked",
    rejectionReasons: ["INSUFFICIENT_CASH_AFTER_BUFFER"],
    paperOrders: [
      {
        clientOrderId: "co-op-dec-strat-spy-cash-v1",
        symbol: "SPY",
        side: "buy",
        notional: "$48,200",
        status: "filled",
        filledQuantity: "78",
        averageFillPrice: "$617.95",
        approverUserId: "user-admin-operator",
        submittedAt: "2026-05-13 15:35",
        reconciledAt: "2026-05-13 15:36",
        paperOrderId: "po-op-dec-strat-spy-cash-v1",
        strategyId: "strat-spy-cash",
        strategyVersionId: "strat-spy-cash-v2",
        decisionId: "dec-strat-spy-cash-v1",
        previewId: "op-dec-strat-spy-cash-v1",
        confidenceId: "conf-strat-spy-cash-v2",
        connectedFinancialAccountId: "cfa-paper-lab",
        providerRequestMetadata: [
          {
            provider: "ALPACA",
            providerEnvironment: "paper",
            requestId: "req-order-spy-v1",
            endpoint: "/v2/orders",
            requestedAt: "2026-05-13T15:35:00Z",
            rawPayloadStored: false,
            source: "provider",
          },
        ],
      },
    ],
  },
];

const auditEvents: AuditEvent[] = [
  {
    auditEventId: "aud-strategy-created",
    platformAccountId: platformAccounts[0]?.id ?? "",
    actorType: "user",
    actorId: "admin-operator",
    action: "strategy.created",
    objectType: "strategy",
    objectId: "strat-aapl-cash",
    outcome: "succeeded",
    reasonCodes: ["STRATEGY_VERSION_CREATED"],
    occurredAt: "2026-05-13 15:40",
  },
  {
    auditEventId: "aud-decision-blocked",
    platformAccountId: platformAccounts[0]?.id ?? "",
    actorType: "system",
    actorId: "stakes-api",
    action: "decision.evaluated",
    objectType: "decision",
    objectId: "dec-strat-aapl-cash-current",
    outcome: "blocked",
    reasonCodes: ["PORTFOLIO_STALE_OR_UNRECONCILED"],
    occurredAt: "2026-05-13 15:42",
  },
  {
    auditEventId: "aud-order-preview",
    platformAccountId: platformAccounts[0]?.id ?? "",
    actorType: "system",
    actorId: "stakes-api",
    action: "order_preview.created",
    objectType: "order_preview",
    objectId: "prev-strat-aapl-cash-current",
    outcome: "blocked",
    reasonCodes: ["INSUFFICIENT_CASH_AFTER_BUFFER"],
    occurredAt: "2026-05-13 15:45",
  },
  {
    auditEventId: "aud-alpaca-request",
    platformAccountId: platformAccounts[0]?.id ?? "",
    actorType: "provider",
    actorId: "alpaca-paper",
    action: "alpaca.request_recorded",
    objectType: "alpaca_request",
    objectId: "alpaca-assets-paper-aapl",
    outcome: "succeeded",
    reasonCodes: ["RAW_PROVIDER_PAYLOAD_NOT_STORED"],
    requestId: "alpaca-assets-paper-aapl",
    occurredAt: "2026-05-13 15:47",
  },
  {
    auditEventId: "aud-etf-kill-switch",
    platformAccountId: platformAccounts[1]?.id ?? "",
    actorType: "user",
    actorId: "admin-operator",
    action: "strategy.validation_completed",
    objectType: "validation",
    objectId: "val-strat-qqq-cash-v1",
    outcome: "succeeded",
    reasonCodes: ["RULE_SCHEMA_VALIDATED", "ASSET_VALIDATION_PASSED"],
    occurredAt: "2026-05-13 15:41",
  },
];

const jobs: Job[] = [
  {
    id: "job-sync",
    platformAccountId: platformAccounts[0]?.id ?? "",
    name: "Alpaca account sync",
    status: "completed",
    updatedAt: "2026-05-10 13:35",
    progressPct: 100,
    logLines: ["Account metadata fetched", "Portfolio snapshot refreshed"],
    resultSummary: { freshness: "fresh", positions: "2" },
  },
  {
    id: "job-backtest",
    platformAccountId: platformAccounts[0]?.id ?? "",
    name: "Backtest bt-001",
    status: "completed",
    updatedAt: "2026-05-10 12:48",
    progressPct: 100,
    logLines: ["LEAN project materialized", "Results parsed"],
    resultSummary: { totalReturn: "18.4%", artifacts: "5" },
  },
  {
    id: "job-strategy-validation",
    platformAccountId: platformAccounts[0]?.id ?? "",
    name: "Strategy validation AAPL v1",
    status: "completed",
    updatedAt: "2026-05-13 15:00",
    progressPct: 100,
    logLines: ["Schema validated", "Risk policy evidence attached"],
    resultSummary: { stage: "validated" },
  },
  {
    id: "job-etf-backtest",
    platformAccountId: platformAccounts[1]?.id ?? "",
    name: "Backtest bt-003",
    status: "running",
    updatedAt: "2026-05-10 13:39",
    progressPct: 64,
    logLines: ["Historical data cached", "LEAN runner active"],
    resultSummary: { stage: "backtest_running" },
  },
];

const screenOrder = screenTemplates.map((screen) => screen.id);

const formatCurrency = (value: number) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(value);

const formatNullableCurrency = (value: number | null) =>
  value === null ? "Unavailable" : formatCurrency(value);

const formatPercent = (value: number, fractionDigits = 1) =>
  `${new Intl.NumberFormat("en-US", {
    maximumFractionDigits: fractionDigits,
    minimumFractionDigits: fractionDigits,
  }).format(value)}%`;

const formatDate = (value: string) => {
  const dateOnlyMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  const dateValue = dateOnlyMatch
    ? new Date(
        Number(dateOnlyMatch[1]),
        Number(dateOnlyMatch[2]) - 1,
        Number(dateOnlyMatch[3]),
      )
    : new Date(value);
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(dateValue);
};

const formatTime = (value: string) => {
  const dateValue = new Date(value);
  if (Number.isNaN(dateValue.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("en-US", {
    hour: "numeric",
    minute: "2-digit",
  }).format(dateValue);
};

const jobProgressPct = (job: Job) =>
  Math.min(
    Math.max(job.progressPct ?? (job.status === "completed" ? 100 : 0), 0),
    100,
  );

const jobStatusTone = (
  status: JobStatus,
): "neutral" | "good" | "warn" | "danger" => {
  if (status === "completed") {
    return "good";
  }
  if (status === "failed") {
    return "danger";
  }
  if (status === "cancelled") {
    return "warn";
  }
  return "neutral";
};

const formatJobResultKey = (key: string) =>
  key
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/_/g, " ")
    .toLowerCase();

const formatDeploymentMode = (mode: Deployment["mode"]) =>
  mode === "automatic" ? "Automatic" : "Supervised";

const formatDeploymentCap = (deployment: Deployment) =>
  `${formatCurrency(deployment.caps.maxNotionalPerOrder)} / order`;

const brokerProviderLabels: Record<BrokerProvider, string> = {
  alpaca: "Alpaca",
  schwab: "Charles Schwab",
  robinhood: "Robinhood Crypto",
};

const brokerAccountModelCopy: Record<BrokerProvider, string> = {
  alpaca: "One API key maps to one Alpaca account.",
  schwab: "One OAuth grant can return multiple eligible account hashes.",
  robinhood: "One API key can read crypto accounts; orders use account number.",
};

const brokerCapabilityLabels: Record<BrokerCapability, string> = {
  credential_storage: "Credential storage",
  credential_validation: "Credential validation",
  account_discovery: "Account discovery",
  account_read: "Account read",
  portfolio_sync: "Portfolio sync",
  positions_read: "Positions read",
  orders_read: "Orders read",
  fills_read: "Fills read",
  market_data: "Market data",
  order_preview: "Order preview",
  order_submit: "Order submit",
  order_modify: "Order modify",
  order_cancel: "Order cancel",
  paper_trading: "Paper trading",
  live_trading: "Live trading",
};

const brokerCapabilitySummary: BrokerCapability[] = [
  "credential_storage",
  "credential_validation",
  "account_discovery",
  "portfolio_sync",
  "paper_trading",
  "live_trading",
];

function brokerHasCapability(
  setup: BrokerIntegrationSetup | undefined,
  capability: BrokerCapability,
) {
  return setup?.capabilities.includes(capability) ?? false;
}

function predictionMarketHasCapability(
  setup: PredictionMarketIntegrationSetup | undefined,
  capability: PredictionMarketCapability,
) {
  return setup?.capabilities.includes(capability) ?? false;
}

const credentialStatusLabels: Record<string, string> = {
  // Readiness
  stored: "Stored",
  validated: "Validated",
  invalid: "Needs attention",
  revoked: "Revoked",
  // Validation
  failed: "Failed",
  unavailable: "Not available",
  pending_validation: "Awaiting validation",
  // Operational (sync / execution)
  ready: "Ready",
  disabled: "Turned off",
  // Account kind
  live_read_only: "Live (read-only)",
  live_trading: "Live trading",
  paper_trading: "Paper trading",
  paper: "Paper",
};

function formatCredentialStatus(status: string) {
  return (
    credentialStatusLabels[status] ??
    status
      .replace(/_/g, " ")
      .replace(/^\w/, (character) => character.toUpperCase())
  );
}

// Turn a backend validation failure into a likely cause + next step.
function describeValidationFailure(
  validation: BrokerCredentialValidation,
): string {
  const category = (validation.errorCategory ?? "").toLowerCase();
  if (category.includes("auth") || validation.providerStatusCode === 401) {
    return "The provider rejected the credentials. The API key or secret is likely expired or revoked — rotate it on the provider and add a fresh route.";
  }
  if (
    category.includes("permission") ||
    validation.providerStatusCode === 403
  ) {
    return "The credentials are missing the required permission. Enable account/trading access for this key on the provider, then validate again.";
  }
  if (category.includes("account") || category.includes("not_found")) {
    return "The account could not be found. Double-check the account number matches one of the provider accounts for these credentials.";
  }
  if (category.includes("rate") || validation.providerStatusCode === 429) {
    return "The provider is rate limiting requests. Wait a moment, then retry validation.";
  }
  if (validation.providerStatus) {
    return `The provider reported: ${validation.providerStatus}. Re-check the secret material, then retry validation.`;
  }
  return "Validation did not succeed. Re-check the secret material and account details, then retry.";
}

function getReadinessStatusTone(
  status: BrokerCredential["readinessStatus"],
): "neutral" | "good" | "warn" | "danger" {
  if (status === "validated") {
    return "good";
  }
  if (status === "stored") {
    return "neutral";
  }
  if (status === "invalid" || status === "revoked") {
    return "danger";
  }
  return "warn";
}

function getValidationStatusTone(
  status: BrokerCredential["validationStatus"],
): "neutral" | "good" | "warn" | "danger" {
  if (status === "validated") {
    return "good";
  }
  if (status === "unavailable") {
    return "neutral";
  }
  return status === "failed" ? "danger" : "warn";
}

function getOperationalStatusTone(
  status: BrokerCredential["syncStatus"] | BrokerCredential["executionStatus"],
): "neutral" | "good" | "warn" | "danger" {
  if (status === "ready") {
    return "good";
  }
  if (status === "unavailable") {
    return "neutral";
  }
  return status === "disabled" ? "danger" : "warn";
}

function brokerCredentialCanSync(credential: BrokerCredential) {
  return credential.syncStatus === "ready";
}

function getBrokerSyncPlaceholder(credential: BrokerCredential) {
  if (credential.syncStatus === "ready") {
    return "Pending sync";
  }
  if (credential.syncStatus === "pending_validation") {
    return "Validate first";
  }
  if (credential.syncStatus === "disabled") {
    return "Sync disabled";
  }
  return "Sync unavailable";
}

function brokerCredentialCanSyncWith(
  credential: BrokerCredential,
  setup: BrokerIntegrationSetup | undefined,
) {
  return (
    brokerHasCapability(setup, "portfolio_sync") &&
    credential.syncStatus === "ready"
  );
}

// Contextual help text explaining why a validation action is or is not available.
function getValidationActionHelpText(
  credential: BrokerCredential,
  setup: BrokerIntegrationSetup | undefined,
) {
  if (
    process.env.NEXT_PUBLIC_LOCAL_API_AUTH_TOKEN &&
    credential.status === "pending_validation"
  ) {
    return "Local paper credentials are stored in memory. Provider validation and balance sync require a configured provider environment.";
  }
  if (!brokerHasCapability(setup, "credential_validation")) {
    return "This provider does not support automated credential validation yet. The route stays stored until provider validation is enabled.";
  }
  if (credential.validationStatus === "validated") {
    return "Credentials already validated against the provider. No further action needed.";
  }
  if (["revoked", "rotated"].includes(credential.status)) {
    return "Credentials were revoked or rotated. Add a fresh route before validating again.";
  }
  if (credential.validationStatus === "failed") {
    return "Last validation attempt failed. Re-check the secret material, then retry validation.";
  }
  return "Run a live validation call against the provider to confirm the stored secret works.";
}

// Contextual help text explaining why a sync action is or is not available.
function getSyncActionHelpText(
  credential: BrokerCredential,
  setup: BrokerIntegrationSetup | undefined,
) {
  if (!brokerHasCapability(setup, "portfolio_sync")) {
    return "Balance sync is not enabled for this provider yet. The route is stored, but no balances will be pulled.";
  }
  if (credential.syncStatus === "ready") {
    return "Pull the latest balances and positions for this stored route from the provider.";
  }
  if (credential.syncStatus === "pending_validation") {
    return "Validate this route first. Balance sync unlocks once the credentials are confirmed.";
  }
  if (credential.syncStatus === "disabled") {
    return "Balance sync is disabled for this route. Re-enable it before syncing.";
  }
  return "Balance sync is currently unavailable for this route.";
}

// Contextual help text explaining why an execution action is or is not available.
function getExecutionHelpText(
  credential: BrokerCredential,
  setup: BrokerIntegrationSetup | undefined,
) {
  if (!brokerHasCapability(setup, "order_submit")) {
    return "Order execution is not enabled for this provider yet.";
  }
  if (credential.executionStatus === "ready") {
    return "This route can submit paper orders once a deployment approves them.";
  }
  if (credential.executionStatus === "pending_validation") {
    return "Validate this route before it can be used for execution.";
  }
  if (credential.executionStatus === "disabled") {
    return "Execution is disabled for this route.";
  }
  return "Execution is currently unavailable for this route.";
}

const brokerCapabilityAvailabilityCopy: Record<
  BrokerCapability,
  { available: string; pending: string }
> = {
  credential_storage: {
    available: "Secure credential storage",
    pending: "Credential storage",
  },
  credential_validation: {
    available: "Validate credentials",
    pending: "Credential validation",
  },
  account_discovery: {
    available: "Discover accounts",
    pending: "Account discovery",
  },
  account_read: {
    available: "Read account balances",
    pending: "Account balance read",
  },
  portfolio_sync: {
    available: "Sync balances",
    pending: "Balance sync",
  },
  positions_read: {
    available: "Read positions",
    pending: "Position read",
  },
  orders_read: {
    available: "Read orders",
    pending: "Order read",
  },
  fills_read: {
    available: "Read fills",
    pending: "Fill read",
  },
  market_data: {
    available: "Market data",
    pending: "Market data",
  },
  order_preview: {
    available: "Preview orders",
    pending: "Order preview",
  },
  order_submit: {
    available: "Submit orders",
    pending: "Order submit",
  },
  order_modify: {
    available: "Modify orders",
    pending: "Order modify",
  },
  order_cancel: {
    available: "Cancel orders",
    pending: "Order cancel",
  },
  paper_trading: {
    available: "Paper trading",
    pending: "Paper trading",
  },
  live_trading: {
    available: "Live trading",
    pending: "Live trading",
  },
};

function formatBrokerTimestamp(value: string | null) {
  if (!value) {
    return "Never";
  }
  return `${formatDate(value)} at ${formatTime(value)}`;
}

const defaultBrokerIntegrationSetups: BrokerIntegrationSetup[] = [
  {
    provider: "alpaca",
    label: "Alpaca",
    tradingScope:
      "Paper US equities through Alpaca Trading API; live credentials may be stored and validated, but live execution remains disabled.",
    supportedEnvironments: ["paper", "live"],
    supportedAssetClasses: ["us_equity"],
    capabilities: [
      "credential_storage",
      "credential_validation",
      "portfolio_sync",
      "order_preview",
      "order_submit",
      "paper_trading",
    ],
    officialDocsUrl: "https://docs.alpaca.markets/docs/trading-api",
    requiredFields: [
      {
        key: "apiKey",
        label: "API key",
        required: true,
        secret: true,
        helpText: "APCA-API-KEY-ID",
      },
      {
        key: "apiSecret",
        label: "API secret",
        required: true,
        secret: true,
        helpText: "APCA-API-SECRET-KEY",
      },
    ],
    setupSteps: [
      "Create paper or live API keys in the Alpaca dashboard.",
      "Choose the matching environment before saving credentials.",
      "Validate the account before using it for execution workflows.",
    ],
    limitations: [
      "Live order submission, status and fills, cancel, and replace are not enabled in Stakes.",
      "Paper validation is not approval for a live pilot.",
    ],
  },
  {
    provider: "schwab",
    label: "Charles Schwab",
    tradingScope:
      "Live brokerage trading through Schwab Trader API Individual.",
    supportedEnvironments: ["live"],
    supportedAssetClasses: ["us_equity", "option"],
    capabilities: [
      "credential_storage",
      "account_discovery",
      "portfolio_sync",
      "market_data",
    ],
    officialDocsUrl:
      "https://developer.schwab.com/products/trader-api--individual/details/documentation/Retail%20Trader%20API%20Production",
    requiredFields: [
      {
        key: "appKey",
        label: "App key",
        required: true,
        secret: true,
        helpText: "Schwab OAuth client id.",
      },
      {
        key: "appSecret",
        label: "App secret",
        required: true,
        secret: true,
        helpText: "Schwab OAuth client secret.",
      },
      {
        key: "redirectUri",
        label: "Callback URL",
        required: true,
        secret: false,
        helpText: "Must match the Schwab app callback URL.",
      },
      {
        key: "authorizationCode",
        label: "Authorization code",
        required: true,
        secret: true,
        helpText: "Returned by Schwab OAuth and exchanged server-side.",
      },
      {
        key: "state",
        label: "Returned state",
        required: true,
        secret: false,
        helpText:
          "Returned by Schwab OAuth and verified before account discovery.",
      },
      {
        key: "accountHash",
        label: "Discovered account hash",
        required: false,
        secret: false,
        helpText:
          "Returned by discovery; manual entry is an advanced fallback only.",
      },
    ],
    setupSteps: [
      "Create an Individual Trader API app in the Schwab Developer Portal.",
      "Enable Accounts and Trading Production and register the callback URL.",
      "Complete OAuth consent and exchange the authorization code for tokens.",
      "Call accountNumbers and save the selected account hash.",
      "If multiple account hashes are returned, save each tradable hash as a separate route.",
    ],
    limitations: ["Schwab production access is live only."],
  },
  {
    provider: "robinhood",
    label: "Robinhood Crypto",
    tradingScope: "Live crypto trading through Robinhood Crypto Trading API.",
    supportedEnvironments: ["live"],
    supportedAssetClasses: ["crypto"],
    capabilities: ["credential_storage"],
    officialDocsUrl: "https://docs.robinhood.com/crypto/trading/",
    requiredFields: [
      {
        key: "apiKey",
        label: "API key",
        required: true,
        secret: true,
        helpText: "x-api-key",
      },
      {
        key: "base64PrivateKey",
        label: "Base64 private key",
        required: true,
        secret: true,
        helpText: "Used for x-signature.",
      },
      {
        key: "accountNumber",
        label: "Crypto account number",
        required: true,
        secret: false,
        helpText: "Required for v2 account-scoped holdings and orders.",
      },
    ],
    setupSteps: [
      "Generate a public/private Ed25519 key pair.",
      "Create a Robinhood Crypto API credential with the public key.",
      "Enable only the Robinhood Crypto API actions needed for the workflow.",
      "Store the API key, base64 private key, and crypto account number.",
      "Use Get Accounts to confirm each crypto account number you want to route through.",
      "Sign requests with x-api-key, x-signature, and x-timestamp.",
    ],
    limitations: [
      "Robinhood Crypto Trading API is available to Robinhood Crypto customers in the United States only.",
      "Robinhood official automated trading is crypto only.",
      "Robinhood equity and option automation are not supported by the official API.",
      "Robinhood Crypto order placement is disabled until Stakes has a crypto execution adapter, audit trail, and kill-switch controls.",
      "Cryptocurrency held through Robinhood Crypto is not FDIC insured or SIPC protected.",
    ],
  },
];

const predictionMarketCapabilityLabels: Record<
  PredictionMarketCapability,
  string
> = {
  market_discovery: "Market discovery",
  market_data: "Market data",
  orderbook_read: "Order book read",
  watchlist: "Watchlist",
  simulated_trading: "Simulated trading",
  strategy_ideas: "Strategy ideas",
  operations_readiness: "Operations readiness",
  credential_storage: "Credential storage",
  credential_validation: "Credential validation",
  geoblock_check: "Geoblock check",
  order_preview: "Order preview",
  order_submit: "Order submit",
  order_cancel: "Order cancel",
  position_sync: "Position sync",
  resolution_sync: "Resolution sync",
  redeem: "Redeem",
};

const defaultPredictionMarketIntegrationSetups: PredictionMarketIntegrationSetup[] =
  [
    {
      provider: "polymarket",
      label: "Polymarket",
      venueType: "prediction_market",
      tradingScope:
        "Read-only prediction market intelligence for events, outcome tokens, order books, and future controlled execution workflows.",
      supportedEnvironments: ["public", "live"],
      supportedCollateralCurrencies: ["pUSD", "USDC"],
      supportedAssetClasses: ["prediction_market"],
      capabilities: [
        "market_discovery",
        "market_data",
        "orderbook_read",
        "strategy_ideas",
        "operations_readiness",
        "geoblock_check",
      ],
      executionStatus: "read_only",
      officialDocsUrl: "https://docs.polymarket.com/",
      requiredFields: [],
      setupSteps: [
        "Browse public market data without credentials.",
        "Keep any future CLOB API credentials and signer material server-side only.",
        "Complete compliance, geoblock, custody, audit, and kill-switch gates before enabling order placement.",
      ],
      limitations: [
        "Real order placement is disabled in Stakes.",
        "Credential storage is not enabled for Polymarket yet.",
        "Prediction market positions are separate from the current stock/cash portfolio model.",
        "Polymarket geographic restrictions must be checked before any future trading workflow.",
      ],
    },
  ];

function getBrokerProviderLabel(provider: BrokerProvider) {
  return brokerProviderLabels[provider] ?? provider;
}

function getBrokerCredentialAccountLabel(credential: BrokerCredential) {
  return credential.providerAccountId ?? `****${credential.secretLast4}`;
}

function getCredentialStatusTone(
  credential: BrokerCredential,
): "neutral" | "good" | "warn" | "danger" {
  return getReadinessStatusTone(credential.readinessStatus);
}

function brokerCredentialCanValidate(
  credential: BrokerCredential,
  setup: BrokerIntegrationSetup | undefined,
) {
  if (
    process.env.NEXT_PUBLIC_LOCAL_API_AUTH_TOKEN &&
    credential.status === "pending_validation"
  ) {
    return false;
  }
  if (!brokerHasCapability(setup, "credential_validation")) {
    return false;
  }
  if (credential.validationStatus === "validated") {
    return false;
  }
  return !["revoked", "rotated"].includes(credential.status);
}

function getBrokerCredentialValidationActionLabel(
  credential: BrokerCredential,
  setup: BrokerIntegrationSetup | undefined,
) {
  if (
    process.env.NEXT_PUBLIC_LOCAL_API_AUTH_TOKEN &&
    credential.status === "pending_validation"
  ) {
    return "Unavailable";
  }
  if (credential.validationStatus === "validated") {
    return "Validated";
  }
  if (!brokerHasCapability(setup, "credential_validation")) {
    return "Unavailable";
  }
  return credential.validationStatus === "failed" ? "Retry" : "Validate";
}

function applyBrokerCredentialValidation(
  credential: BrokerCredential,
  validation: BrokerCredentialValidation,
): BrokerCredential {
  if (validation.outcome !== "validated") {
    return {
      ...credential,
      status: "pending_validation",
      readinessStatus: "stored",
      validationStatus: "failed",
      syncStatus: "pending_validation",
      executionStatus: "pending_validation",
    };
  }

  return {
    ...credential,
    status: "active",
    readinessStatus: "validated",
    validationStatus: "validated",
    syncStatus:
      credential.provider === "alpaca" && credential.environment === "paper"
        ? "ready"
        : credential.syncStatus,
    executionStatus:
      credential.provider === "alpaca" && credential.environment === "paper"
        ? "ready"
        : credential.executionStatus,
    providerAccountId:
      validation.providerAccountId ?? credential.providerAccountId,
    lastValidatedAt: validation.requestMetadata.requestedAt,
  };
}

function TaskViewTabs({
  activeId,
  onChange,
  tabs,
}: {
  activeId: string;
  onChange: (id: string) => void;
  tabs: { id: string; label: string; description: string; badge?: string }[];
}) {
  return (
    <div className="task-view-tabs" role="tablist">
      {tabs.map((tab) => (
        <button
          aria-selected={activeId === tab.id}
          className={activeId === tab.id ? "is-active" : ""}
          key={tab.id}
          onClick={() => onChange(tab.id)}
          role="tab"
          type="button"
        >
          <span>{tab.label}</span>
          <strong>{tab.description}</strong>
          {tab.badge && <em>{tab.badge}</em>}
        </button>
      ))}
    </div>
  );
}

const getStockMarketValue = (account: ConnectedAccount) =>
  account.positions.reduce(
    (total, position) => total + position.marketValue,
    0,
  );

const getNormalizedHoldings = (
  account: ConnectedAccount,
): PortfolioHolding[] => {
  const dataStatus: PortfolioHolding["dataStatus"] = account.freshness;
  return [
    ...account.positions.map((position) => ({
      holdingType: "stock" as const,
      symbol: position.symbol,
      quantity: position.quantity,
      marketValue: position.marketValue,
      allocationPct: getAllocationPct(position.marketValue, account.equity),
      averageEntryPrice: null,
      dataStatus,
    })),
    {
      holdingType: "cash" as const,
      symbol: "CASH",
      quantity: null,
      marketValue: account.cash,
      allocationPct: getAllocationPct(account.cash, account.equity),
      averageEntryPrice: null,
      dataStatus,
    },
  ];
};

const getTopHoldings = (holdings: PortfolioHolding[], limit = 4) =>
  [...holdings]
    .sort((left, right) => right.marketValue - left.marketValue)
    .slice(0, limit);

const formatSource = (source: Strategy["source"]) =>
  source === "AI_GENERATED" ? "AI generated" : "Manual";

const formatRule = (rule: StrategyRule) => {
  const condition = rule.condition.replaceAll("_", " ");
  if (rule.movingAverageDays) {
    return `${condition}, ${rule.movingAverageDays}D`;
  }
  if (rule.lookbackDays) {
    return `${condition}, ${rule.lookbackDays}D`;
  }
  if (rule.driftThresholdPct) {
    return `${condition}, ${formatPercent(rule.driftThresholdPct)}`;
  }
  return condition;
};

const createValidatedAssetValidation = (symbol: string) => ({
  provider: "ALPACA" as const,
  providerAssetId: `alpaca-${symbol.toLowerCase()}`,
  symbol,
  name: `${symbol} asset`,
  assetClass: "us_equity" as const,
  exchange: "NASDAQ",
  status: "validated" as const,
  active: true,
  tradable: true,
  fractionalTradable: true,
  marginable: true,
  shortable: true,
  easyToBorrow: true,
  validatedAt: "2026-05-13T15:00:00Z",
  requestMetadata: {
    provider: "ALPACA" as const,
    providerEnvironment: "paper" as const,
    requestId: `alpaca-assets-paper-${symbol.toLowerCase()}`,
    endpoint: `/v2/assets/${symbol}`,
    requestedAt: "2026-05-13T15:15:00Z",
    rawPayloadStored: false as const,
  },
  warnings: [],
});

const getStrategyValidationStatus = (strategy: Strategy) => {
  if (strategy.strategyType === "single_stock_vs_cash") {
    return strategy.assetValidation.status;
  }
  return strategy.assetValidations.every(
    (assetValidation: { status: string }) =>
      assetValidation.status === "validated",
  )
    ? "validated"
    : "unsupported";
};

const getTargetAllocationLabel = (strategy: Strategy) => {
  if (strategy.strategyType === "single_stock_vs_cash") {
    return `${strategy.assetValidation.symbol} ${formatPercent(
      strategy.targetStockAllocationPct,
    )}, cash ${formatPercent(strategy.targetCashAllocationPct)}`;
  }

  return `${strategy.universeSymbols[0]} ${formatPercent(
    strategy.targetStockAllocationsPct[0],
  )}, ${strategy.universeSymbols[1]} ${formatPercent(
    strategy.targetStockAllocationsPct[1],
  )}, cash ${formatPercent(strategy.targetCashAllocationPct)}`;
};

const getAssetValidationLabel = (strategy: Strategy) => {
  if (strategy.strategyType === "single_stock_vs_cash") {
    const validation = strategy.assetValidation;
    return `${validation.symbol} ${validation.exchange ?? "unknown exchange"}, ${validation.tradable ? "tradable" : "not tradable"}, request ${validation.requestMetadata.requestId}`;
  }

  return strategy.assetValidations
    .map(
      (validation: {
        symbol: string;
        exchange: string | null;
        tradable: boolean;
      }) =>
        `${validation.symbol} ${validation.exchange ?? "unknown exchange"}, ${validation.tradable ? "tradable" : "not tradable"}`,
    )
    .join("; ");
};

const getStrategyRuleDefinitions = (strategy: Strategy) => {
  if (strategy.strategyType === "single_stock_vs_cash") {
    return [
      ["Entry rule", strategy.entryRule],
      ["Exit rule", strategy.exitRule],
      ["Rebalance rule", strategy.rebalanceRule],
    ] as const;
  }

  return [
    ["Switch rule", strategy.switchRule],
    ["Cash defense rule", strategy.cashDefenseRule],
    ["Rebalance rule", strategy.rebalanceRule],
  ] as const;
};

const getDecisionTone = (action: Decision["action"]) => {
  if (action === "PAUSE" || action === "SELL") {
    return "warn";
  }
  if (action === "HOLD_STOCK" || action === "HOLD_CASH") {
    return "neutral";
  }
  return "good";
};

const formatTradeCallLabel = (value: string) =>
  value
    .replace(/_/g, " ")
    .toLowerCase()
    .replace(/^\w/, (character) => character.toUpperCase());

const getTradeCallTone = (
  finalCall: TradeCall["finalCall"],
): "neutral" | "good" | "warn" | "danger" => {
  if (finalCall === "BUY_CALL") {
    return "good";
  }
  if (finalCall === "SELL_CALL" || finalCall === "NO_TRADE") {
    return "warn";
  }
  return "danger";
};

const getVerificationTone = (
  status: TradeCall["verification"]["status"],
): "good" | "danger" => (status === "PASS" ? "good" : "danger");

const getTradeCallConfidenceTone = (
  label: TradeCall["confidenceLabel"],
): "neutral" | "good" | "warn" => {
  if (label === "higher") {
    return "good";
  }
  return label === "lower" ? "warn" : "neutral";
};

const getTradeCallRiskTone = (
  label: TradeCall["riskLabel"],
): "neutral" | "good" | "warn" => {
  if (label === "lower") {
    return "good";
  }
  return label === "higher" ? "warn" : "neutral";
};

const getTradeCallRoleTone = (
  status: TradeCallRoleRecord["status"],
): "good" | "warn" | "danger" => {
  if (status === "complete") {
    return "good";
  }
  return status === "conditional" ? "warn" : "danger";
};

const formatTradeCallSourceName = (source: string) =>
  source.replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase();

const formatTradeCallOptionalNumber = (value: number | null, suffix = "") =>
  value === null
    ? "Unavailable"
    : `${new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(value)}${suffix}`;

const buildSingleStockDecisionSummary = (
  strategy: Strategy,
  account?: ConnectedAccount,
): SingleStockDecision | undefined => {
  if (strategy.strategyType !== "single_stock_vs_cash" || !account) {
    return undefined;
  }

  const position = account.positions.find(
    (accountPosition) => accountPosition.symbol === strategy.universeSymbols[0],
  );
  const currentStockAllocationPct = position
    ? getAllocationPct(position.marketValue, account.equity)
    : 0;
  const currentCashAllocationPct = getAllocationPct(
    account.cash,
    account.equity,
  );
  const driftPct = Number(
    (strategy.targetStockAllocationPct - currentStockAllocationPct).toFixed(2),
  );
  const cashDriftPct = Number(
    (strategy.targetCashAllocationPct - currentCashAllocationPct).toFixed(2),
  );
  const riskReasonCodes = [
    ...(account.freshness === "fresh" ? [] : ["PORTFOLIO_DATA_NOT_FRESH"]),
    ...(account.reconciliationStatus === "reconciled"
      ? []
      : ["PORTFOLIO_UNRECONCILED"]),
    ...(account.syncStatus === "synced" ? [] : ["PORTFOLIO_SYNC_NOT_COMPLETE"]),
  ];
  const entrySignalActive = true;
  const exitSignalActive = false;

  let action: SingleStockDecision["action"] = "HOLD_STOCK";
  let reasonCodes: string[] = [];
  let orderIntentAllowed = false;

  if (riskReasonCodes.length > 0) {
    action = "PAUSE";
    reasonCodes = ["DECISION_BLOCKED", ...riskReasonCodes];
  } else if (!position) {
    action = entrySignalActive ? "BUY" : "HOLD_CASH";
    orderIntentAllowed = entrySignalActive;
    reasonCodes = entrySignalActive
      ? [
          "NO_CURRENT_STOCK_POSITION",
          "ENTRY_SIGNAL_ACTIVE",
          "TARGET_STOCK_ALLOCATION_ABOVE_CURRENT",
        ]
      : ["NO_CURRENT_STOCK_POSITION", "ENTRY_SIGNAL_INACTIVE"];
  } else if (exitSignalActive) {
    action = "SELL";
    orderIntentAllowed = true;
    reasonCodes = ["EXIT_SIGNAL_ACTIVE", "MOVE_STOCK_TO_CASH"];
  } else if (
    Math.abs(driftPct) >= (strategy.rebalanceRule.driftThresholdPct ?? 5)
  ) {
    action = "REBALANCE";
    orderIntentAllowed = true;
    reasonCodes = ["ALLOCATION_DRIFT_EXCEEDS_THRESHOLD"];
  } else {
    action = "HOLD_STOCK";
    reasonCodes = ["POSITION_HELD", "NO_EXIT_SIGNAL", "DRIFT_WITHIN_THRESHOLD"];
  }

  return {
    decisionId: `dec-${strategy.strategyVersionId}`,
    platformAccountId: strategy.platformAccountId,
    strategyId: strategy.strategyId,
    strategyVersionId: strategy.strategyVersionId,
    strategyType: "single_stock_vs_cash",
    action,
    currentStockAllocationPct,
    targetStockAllocationPct: strategy.targetStockAllocationPct,
    currentCashAllocationPct,
    targetCashAllocationPct: strategy.targetCashAllocationPct,
    driftPct,
    allocationDrift: [
      {
        symbol: strategy.universeSymbols[0],
        currentAllocationPct: currentStockAllocationPct,
        targetAllocationPct: strategy.targetStockAllocationPct,
        driftPct,
      },
      {
        symbol: "CASH",
        currentAllocationPct: currentCashAllocationPct,
        targetAllocationPct: strategy.targetCashAllocationPct,
        driftPct: cashDriftPct,
      },
    ],
    dataFreshnessStatus: account.freshness,
    riskCheckStatus: riskReasonCodes.length > 0 ? "blocked" : "passed",
    orderIntentAllowed,
    reasonCodes,
    riskReasonCodes,
    confidenceSnapshot: strategy.latestConfidence,
    evaluatedAt: "2026-05-13T15:05:00Z",
  };
};

const buildTwoStockDecisionSummary = (
  strategy: Strategy,
  account?: ConnectedAccount,
): TwoStockDecision | undefined => {
  if (
    strategy.strategyType !== "two_stock_relative_strength_vs_cash" ||
    !account
  ) {
    return undefined;
  }

  const [primarySymbol, secondarySymbol] = strategy.universeSymbols;
  const primaryPosition = account.positions.find(
    (position) => position.symbol === primarySymbol,
  );
  const secondaryPosition = account.positions.find(
    (position) => position.symbol === secondarySymbol,
  );
  const currentPrimaryAllocationPct = primaryPosition
    ? getAllocationPct(primaryPosition.marketValue, account.equity)
    : 0;
  const currentSecondaryAllocationPct = secondaryPosition
    ? getAllocationPct(secondaryPosition.marketValue, account.equity)
    : 0;
  const currentStockAllocationPct = Number(
    (currentPrimaryAllocationPct + currentSecondaryAllocationPct).toFixed(2),
  );
  const targetStockAllocationPct = Number(
    strategy.targetStockAllocationsPct
      .reduce((total, value) => total + value, 0)
      .toFixed(2),
  );
  const currentCashAllocationPct = getAllocationPct(
    account.cash,
    account.equity,
  );
  const primaryDriftPct = Number(
    (
      strategy.targetStockAllocationsPct[0] - currentPrimaryAllocationPct
    ).toFixed(2),
  );
  const secondaryDriftPct = Number(
    (
      strategy.targetStockAllocationsPct[1] - currentSecondaryAllocationPct
    ).toFixed(2),
  );
  const driftPct = Number(
    (targetStockAllocationPct - currentStockAllocationPct).toFixed(2),
  );
  const cashDriftPct = Number(
    (strategy.targetCashAllocationPct - currentCashAllocationPct).toFixed(2),
  );
  const riskReasonCodes = [
    ...(account.freshness === "fresh" ? [] : ["PORTFOLIO_DATA_NOT_FRESH"]),
    ...(account.reconciliationStatus === "reconciled"
      ? []
      : ["PORTFOLIO_UNRECONCILED"]),
    ...(account.syncStatus === "synced" ? [] : ["PORTFOLIO_SYNC_NOT_COMPLETE"]),
  ];
  const riskCheckStatus = riskReasonCodes.length > 0 ? "blocked" : "passed";
  const driftThreshold = strategy.rebalanceRule.driftThresholdPct ?? 5;
  const driftExceedsThreshold =
    Math.abs(primaryDriftPct) >= driftThreshold ||
    Math.abs(secondaryDriftPct) >= driftThreshold;
  const action: TwoStockDecision["action"] =
    riskReasonCodes.length > 0
      ? "PAUSE"
      : driftExceedsThreshold
        ? "REBALANCE"
        : "HOLD_STOCK";
  const reasonCodes =
    riskReasonCodes.length > 0
      ? ["DECISION_BLOCKED", ...riskReasonCodes]
      : driftExceedsThreshold
        ? [
            "ALLOCATION_DRIFT_EXCEEDS_THRESHOLD",
            "MULTI_STOCK_ORDER_PREVIEW_REQUIRED",
          ]
        : ["RELATIVE_STRENGTH_SIGNAL_ACTIVE", "DRIFT_WITHIN_THRESHOLD"];

  return {
    decisionId: `dec-${strategy.strategyVersionId}`,
    platformAccountId: strategy.platformAccountId,
    strategyId: strategy.strategyId,
    strategyVersionId: strategy.strategyVersionId,
    strategyType: "two_stock_relative_strength_vs_cash",
    action,
    currentStockAllocationPct,
    targetStockAllocationPct,
    currentCashAllocationPct,
    targetCashAllocationPct: strategy.targetCashAllocationPct,
    driftPct,
    primarySymbol,
    primaryCurrentAllocationPct: currentPrimaryAllocationPct,
    primaryTargetAllocationPct: strategy.targetStockAllocationsPct[0],
    primaryDriftPct,
    secondarySymbol,
    secondaryCurrentAllocationPct: currentSecondaryAllocationPct,
    secondaryTargetAllocationPct: strategy.targetStockAllocationsPct[1],
    secondaryDriftPct,
    allocationDrift: [
      {
        symbol: primarySymbol,
        currentAllocationPct: currentPrimaryAllocationPct,
        targetAllocationPct: strategy.targetStockAllocationsPct[0],
        driftPct: primaryDriftPct,
      },
      {
        symbol: secondarySymbol,
        currentAllocationPct: currentSecondaryAllocationPct,
        targetAllocationPct: strategy.targetStockAllocationsPct[1],
        driftPct: secondaryDriftPct,
      },
      {
        symbol: "CASH",
        currentAllocationPct: currentCashAllocationPct,
        targetAllocationPct: strategy.targetCashAllocationPct,
        driftPct: cashDriftPct,
      },
    ],
    dataFreshnessStatus: account.freshness,
    riskCheckStatus,
    orderIntentAllowed: false,
    reasonCodes,
    riskReasonCodes,
    confidenceSnapshot: strategy.latestConfidence,
    evaluatedAt: "2026-05-13T15:05:00Z",
  };
};

const buildDecisionSummary = (
  strategy: Strategy,
  account?: ConnectedAccount,
): Decision | undefined => {
  if (strategy.strategyType === "single_stock_vs_cash") {
    return buildSingleStockDecisionSummary(strategy, account);
  }
  return buildTwoStockDecisionSummary(strategy, account);
};

type DecisionPreviewReadinessItem = {
  id: string;
  label: string;
  description: string;
  status: WorkflowReadinessItem["status"];
  statusLabel: string;
};

function buildDecisionPreviewReadinessItems(
  decision: Decision,
): DecisionPreviewReadinessItem[] {
  const dataIsFresh = decision.dataFreshnessStatus === "fresh";
  const riskPassed = decision.riskCheckStatus === "passed";
  const confidenceStatus = decision.confidenceSnapshot.status;
  const confidenceIsReady =
    confidenceStatus === "validated" ||
    confidenceStatus === "backtested" ||
    confidenceStatus === "paper_observed";
  const confidenceIsBlocked =
    confidenceStatus === "degraded" || confidenceStatus === "expired";
  const actionableDecision =
    decision.action !== "HOLD_STOCK" && decision.action !== "HOLD_CASH";

  return [
    {
      id: "data",
      label: "Data freshness",
      description: dataIsFresh
        ? "Portfolio data is fresh enough for preview generation."
        : "Refresh portfolio data before generating a preview.",
      status: dataIsFresh ? "complete" : "blocked",
      statusLabel: dataIsFresh ? "fresh" : decision.dataFreshnessStatus,
    },
    {
      id: "risk",
      label: "Risk gate",
      description: riskPassed
        ? "Risk checks passed for the current account snapshot."
        : decision.riskReasonCodes.join(", ") ||
          "Risk checks are blocking this decision.",
      status: riskPassed ? "complete" : "blocked",
      statusLabel: riskPassed ? "passed" : "blocked",
    },
    {
      id: "confidence",
      label: "Confidence",
      description: confidenceIsReady
        ? `${decision.confidenceSnapshot.label} confidence at ${decision.confidenceSnapshot.score}/100 is available for evidence.`
        : "Confidence evidence needs review before preview generation.",
      status: confidenceIsReady
        ? "complete"
        : confidenceIsBlocked
          ? "blocked"
          : "pending",
      statusLabel: confidenceStatus,
    },
    {
      id: "intent",
      label: "Order intent",
      description: decision.orderIntentAllowed
        ? `${decision.action} action can generate an order preview.`
        : decision.strategyType === "two_stock_relative_strength_vs_cash"
          ? "Multi-symbol order preview is not available yet; review allocation drift before execution work."
          : actionableDecision
            ? `${decision.action} action is blocked until readiness items clear.`
            : `${decision.action} decision does not require a paper order preview.`,
      status: decision.orderIntentAllowed
        ? "complete"
        : actionableDecision
          ? "blocked"
          : "pending",
      statusLabel: decision.orderIntentAllowed
        ? "eligible"
        : decision.strategyType === "two_stock_relative_strength_vs_cash"
          ? "not supported"
          : actionableDecision
            ? "blocked"
            : "no trade",
    },
  ];
}

function connectedAccountsFromApi(
  accountSummaries: ConnectedAccountSummary[],
  portfolioSnapshots: PortfolioSnapshot[] = [],
): ConnectedAccount[] {
  return accountSummaries.map((account) => {
    const snapshot =
      portfolioSnapshots.find(
        (portfolioSnapshot) =>
          portfolioSnapshot.connectedFinancialAccountId === account.id,
      );
    const holdings = snapshot?.holdings ?? [];
    return {
      id: account.id,
      platformAccountId: account.platformAccountId,
      provider: account.provider,
      nickname: account.nickname,
      kind: account.kind,
      equity: account.equity,
      cash: account.cash,
      buyingPower: account.buyingPower,
      pnl: 0,
      freshness: account.freshness,
      reconciliationStatus: account.reconciliationStatus,
      syncStatus: account.syncStatus,
      requestMetadata: account.requestMetadata,
      providerAccountId: account.providerAccountId,
      capabilities: account.capabilities,
      lastAttemptedRefreshAt: account.lastAttemptedRefreshAt,
      lastSuccessfulRefreshAt: account.lastSuccessfulRefreshAt,
      syncError: account.syncError,
      positions: holdings
        .filter((holding) => holding.holdingType === "stock")
        .map((holding) => ({
          symbol: holding.symbol,
          quantity: holding.quantity ?? 0,
          marketValue: holding.marketValue,
          dayChange: "n/a",
        })),
    };
  });
}

function backtestFromApi(backtest: BacktestResult): Backtest {
  return {
    id: backtest.backtestId,
    platformAccountId: backtest.platformAccountId,
    strategyId: backtest.strategyId,
    strategyName: `${backtest.strategyName} ${backtest.symbol}`,
    status: backtest.status,
    startDate: backtest.startDate,
    endDate: backtest.endDate,
    totalReturn: formatPercent(backtest.totalReturnPct),
    annualizedReturn: formatPercent(backtest.annualizedReturnPct, 2),
    sharpe: "n/a",
    maxDrawdown: formatPercent(backtest.maxDrawdownPct),
    turnover: formatPercent(backtest.turnoverPct),
    volatility: formatPercent(backtest.volatilityPct),
    fees: formatPercent(backtest.feesPct),
    slippage: formatPercent(backtest.slippagePct),
    universe: backtest.universeSymbols.join(" + "),
    assumptions: backtest.assumptions,
    limitations: backtest.limitations,
    failureCases: backtest.failureCases,
    benchmarkDelta: formatBenchmarkDelta(
      backtest.status,
      backtest.benchmarkDeltaPct,
    ),
    benchmarkReturnPct: backtest.benchmarkReturnPct,
    benchmarkDeltaPct: backtest.benchmarkDeltaPct,
    targetStockAllocationPct: backtest.targetStockAllocationPct,
    strategyDefinition: backtest.strategyDefinition,
    timeInCash: formatPercent(backtest.timeInCashPct),
    decisionCounts: `${backtest.decisionCounts.buy} buy, ${backtest.decisionCounts.holdStock} hold, ${backtest.decisionCounts.sell} sell, ${backtest.decisionCounts.holdCash} cash`,
    barCount: backtest.barCount,
    inputHash: backtest.inputHash,
    requestId: backtest.requestMetadata.requestId,
    marketDataSnapshot: backtest.marketDataSnapshot,
    marketDataSnapshotId: backtest.marketDataSnapshot?.snapshotId ?? null,
    marketDataContentHash: backtest.marketDataSnapshot?.contentHash ?? null,
    marketDataRetentionDays: backtest.marketDataSnapshot?.retentionDays ?? null,
    marketDataSeries:
      backtest.marketDataSnapshot?.series
        .map((series) => `${series.symbol}: ${series.bars.length} bars`)
        .join(", ") ?? "Not available",
    missingDataFlags: backtest.missingDataFlags,
    warning: backtest.warnings[0] ?? "No warnings",
  };
}

function auditEventFromApi(event: ApiAuditEvent): AuditEvent {
  return {
    auditEventId: event.auditEventId,
    platformAccountId: event.platformAccountId,
    actorType: event.actorType,
    actorId: event.actorId,
    action: event.action,
    objectType: event.objectType,
    objectId: event.objectId,
    outcome: event.outcome,
    reasonCodes: event.reasonCodes,
    reason: event.reason,
    evidenceFingerprint: event.evidenceFingerprint,
    idempotencyKey: event.idempotencyKey,
    requestId: event.requestMetadata?.requestId,
    occurredAt: event.occurredAt,
  };
}

function deploymentsFromPaperOrders(orders: PaperOrder[]): Deployment[] {
  if (orders.length === 0) {
    return [];
  }

  return [
    {
      id: "dep-api-paper-orders",
      platformAccountId: orders[0]?.platformAccountId ?? "",
      strategyVersionId: orders[0]?.strategyVersionId ?? "current",
      strategyName: "API paper orders",
      strategyVersion: "current",
      connectedAccountName: orders[0]?.connectedFinancialAccountId ?? "paper",
      connectedFinancialAccountId:
        orders[0]?.connectedFinancialAccountId ?? null,
      allocation: "API managed",
      environment: "paper",
      mode: "supervised",
      schedule: "manual",
      status: "running",
      caps: {
        maxNotionalPerOrder: orders.reduce(
          (max, order) => Math.max(max, order.notional),
          0,
        ),
        maxDailyNotional: orders.reduce(
          (total, order) => total + order.notional,
          0,
        ),
        maxDailyOrders: orders.length,
      },
      approvedByUserId: orders[0]?.approval.approverUserId ?? null,
      drift: "n/a",
      lastRun: orders[0]?.submittedAt ?? "n/a",
      nextRun: "n/a",
      previewStatus: "approved",
      previewSide: orders[0]?.side ?? "none",
      estimatedCashImpact: formatCurrency(
        orders.reduce((total, order) => total + order.notional, 0),
      ),
      projectedCashAllocation: "n/a",
      gateSummary: "API gate summary",
      rejectionReasons: [],
      paperOrders: orders.map((order) => ({
        clientOrderId: order.clientOrderId,
        symbol: order.symbol,
        side: order.side,
        notional: formatCurrency(order.notional),
        status: order.status,
        filledQuantity: String(order.filled.filledQuantity),
        averageFillPrice: order.filled.averageFillPrice
          ? formatCurrency(order.filled.averageFillPrice)
          : "pending",
        approverUserId: order.approval.approverUserId,
        submittedAt: order.submittedAt,
        reconciledAt: order.reconciledAt,
        paperOrderId: order.paperOrderId,
        strategyId: order.strategyId,
        strategyVersionId: order.strategyVersionId,
        decisionId: order.decisionId,
        previewId: order.previewId,
        confidenceId: order.confidenceId,
        connectedFinancialAccountId: order.connectedFinancialAccountId,
        providerRequestMetadata: order.providerRequestMetadata,
      })),
    },
  ];
}

export default function Home() {
  const [isLoggedIn, setIsLoggedIn] = useState(false);
  const [isRestoringSession, setIsRestoringSession] = useState(true);
  const [sessionToken, setSessionToken] = useState<string | null>(null);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [accountRows, setAccountRows] = useState<PlatformAccountView[]>([]);
  const [activeAccountState, setActiveAccountState] =
    useState<PlatformAccountView | null>(null);
  const [isActiveAccountContextReady, setIsActiveAccountContextReady] =
    useState(false);
  const [accountUsers, setAccountUsers] = useState<UserProfile[]>([]);
  const [accountConnectedAccountsState, setAccountConnectedAccountsState] =
    useState<ConnectedAccount[]>([]);
  const [accountBrokerCredentialsState, setAccountBrokerCredentialsState] =
    useState<BrokerCredential[]>([]);
  const accountLoadRequestRef = useRef(0);
  const loadedAccountRef = useRef<PlatformAccountView | null>(null);
  const accountLoadRef = useRef<{
    accountId: string;
    promise: Promise<void>;
  } | null>(null);
  const accountLoadErrorRef = useRef<string | null>(null);
  const authSessionGenerationRef = useRef(0);
  const authSessionTokenRef = useRef<string | null>(null);
  const hydratedAuthUserIdRef = useRef<string | null>(null);
  const jobsRequestCacheRef = useRef<ScopedRequestCache<Job[]> | null>(null);
  const backtestsRequestCacheRef = useRef<
    ScopedRequestCache<BacktestResult[]> | null
  >(null);
  const jobsRequestCache =
    jobsRequestCacheRef.current ??
    (jobsRequestCacheRef.current = createScopedRequestCache<Job[]>(
      progressResourceCacheMaxAgeMs,
    ));
  const backtestsRequestCache =
    backtestsRequestCacheRef.current ??
    (backtestsRequestCacheRef.current =
      createScopedRequestCache<BacktestResult[]>(
        progressResourceCacheMaxAgeMs,
      ));
  const authHydrationRef = useRef<AuthSessionHydrationCoordinator<void> | null>(
    null,
  );
  const authHydration =
    authHydrationRef.current ??
    (authHydrationRef.current = createAuthSessionHydrationCoordinator<void>());
  const activeAccountSwitchRequestRef = useRef(0);
  const brokerCredentialRequestRef = useRef(0);
  const brokerCredentialLatestValidationRequestRef = useRef<
    Record<string, number>
  >({});
  const brokerCredentialLatestSyncRequestRef = useRef<Record<string, number>>(
    {},
  );
  const [
    brokerCredentialValidationStates,
    setBrokerCredentialValidationStates,
  ] = useState<Record<string, RequestState<BrokerCredentialValidation>>>({});
  const [brokerCredentialSyncStates, setBrokerCredentialSyncStates] = useState<
    Record<string, RequestState<PortfolioSnapshot>>
  >({});
  const [brokerIntegrationSetups, setBrokerIntegrationSetups] = useState<
    BrokerIntegrationSetup[]
  >(defaultBrokerIntegrationSetups);
  const [
    predictionMarketIntegrationSetups,
    setPredictionMarketIntegrationSetups,
  ] = useState<PredictionMarketIntegrationSetup[]>(
    defaultPredictionMarketIntegrationSetups,
  );
  const [predictionMarketSearchState, setPredictionMarketSearchState] =
    useState<PredictionMarketSearchResponse | null>(null);
  const [
    predictionMarketCredentialReadinessState,
    setPredictionMarketCredentialReadinessState,
  ] = useState<PredictionMarketCredentialReadinessResponse | null>(null);
  const [
    predictionMarketComplianceGateState,
    setPredictionMarketComplianceGateState,
  ] = useState<PredictionMarketComplianceGateResponse | null>(null);
  const [
    predictionMarketRedemptionGateState,
    setPredictionMarketRedemptionGateState,
  ] = useState<PredictionMarketRedemptionGateResponse | null>(null);
  const [predictionMarketRiskPolicyState, setPredictionMarketRiskPolicyState] =
    useState<PredictionMarketRiskPolicyResponse | null>(null);
  const [
    predictionMarketStrategyIdeasState,
    setPredictionMarketStrategyIdeasState,
  ] = useState<PredictionMarketStrategyIdeasResponse | null>(null);
  const [
    predictionMarketOperationsReadinessState,
    setPredictionMarketOperationsReadinessState,
  ] = useState<PredictionMarketOperationsReadinessResponse | null>(null);
  const [predictionMarketDetailState, setPredictionMarketDetailState] =
    useState<PredictionMarketDetailResponse | null>(null);
  const [predictionMarketOrderbookState, setPredictionMarketOrderbookState] =
    useState<PredictionMarketOrderbookResponse | null>(null);
  const [predictionMarketPositionsState, setPredictionMarketPositionsState] =
    useState<PredictionMarketPositionsResponse | null>(null);
  const [predictionMarketRealOrdersState, setPredictionMarketRealOrdersState] =
    useState<PredictionMarketRealOrdersResponse | null>(null);
  const [predictionMarketSimulationState, setPredictionMarketSimulationState] =
    useState<PredictionMarketSimulatedOrderPreviewsResponse | null>(null);
  const [predictionMarketWatchlistState, setPredictionMarketWatchlistState] =
    useState<PredictionMarketWatchlistResponse | null>(null);
  const [accountPortfolioSnapshotsState, setAccountPortfolioSnapshotsState] =
    useState<PortfolioSnapshot[]>([]);
  const [
    accountPortfolioSnapshotHistoryState,
    setAccountPortfolioSnapshotHistoryState,
  ] = useState<PortfolioSnapshot[]>([]);
  const [
    accountPerformanceAttributionState,
    setAccountPerformanceAttributionState,
  ] = useState<PerformanceAttribution | null>(null);
  const [accountBacktestsState, setAccountBacktestsState] = useState<
    Backtest[]
  >([]);
  const [selectedBacktestId, setSelectedBacktestId] = useState("");
  const backtestMutationRef = useRef(0);
  const [accountTradeCallsState, setAccountTradeCallsState] = useState<
    TradeCall[]
  >([]);
  const [accountDeploymentsState, setAccountDeploymentsState] = useState<
    Deployment[]
  >([]);
  const [accountAutomationCyclesState, setAccountAutomationCyclesState] =
    useState<AutomationCycle[]>([]);
  const [
    accountAutomationCycleCursorState,
    setAccountAutomationCycleCursorState,
  ] = useState<string | null>(null);
  const [accountAutomationCyclesHasMore, setAccountAutomationCyclesHasMore] =
    useState(false);
  const [isLoadingMoreAutomationCycles, setIsLoadingMoreAutomationCycles] =
    useState(false);
  const [accountJobsState, setAccountJobsState] = useState<Job[]>([]);
  const [isPollingProgress, setIsPollingProgress] = useState(false);
  const [progressLastUpdatedAt, setProgressLastUpdatedAt] = useState("");
  const [progressPollError, setProgressPollError] = useState("");
  const [accountAlertsState, setAccountAlertsState] = useState<AlertSummary[]>(
    [],
  );
  const [accountRiskPolicyState, setAccountRiskPolicyState] =
    useState<RiskPolicy | null>(null);
  const [accountRiskChecksState, setAccountRiskChecksState] = useState<
    RiskCheck[]
  >([]);
  const [accountProviderRequestsState, setAccountProviderRequestsState] =
    useState<ProviderRequest[]>([]);
  const [accountSettingsState, setAccountSettingsState] =
    useState<AccountSettings | null>(null);
  const [accountRetentionPolicyState, setAccountRetentionPolicyState] =
    useState<RetentionPolicy | null>(null);
  const [accountReleaseGateState, setAccountReleaseGateState] =
    useState<ReleaseGateReadiness | null>(null);
  const [
    accountSupportedStrategySymbolsState,
    setAccountSupportedStrategySymbolsState,
  ] = useState<SupportedStrategySymbols | null>(null);
  const [accountAuditEventsState, setAccountAuditEventsState] = useState<
    AuditEvent[]
  >([]);
  const [accountPilotEnrollmentsState, setAccountPilotEnrollmentsState] =
    useState<PilotEnrollment[]>([]);
  const [accountPilotEnrollmentError, setAccountPilotEnrollmentError] =
    useState("");
  const [accountExecutionControlsState, setAccountExecutionControlsState] =
    useState<ExecutionControls | null>(null);
  const [isAccountDataLoading, setIsAccountDataLoading] = useState(true);
  const [isPortfolioDataLoading, setIsPortfolioDataLoading] =
    useState(true);
  const [isWorkflowReadinessLoading, setIsWorkflowReadinessLoading] =
    useState(true);
  const [isRiskChecksLoading, setIsRiskChecksLoading] = useState(true);
  const [dataError, setDataError] = useState("");
  const [authError, setAuthError] = useState("");
  const [profileType, setProfileType] = useState<ProfileType>("admin");
  const [activeScreenId, setActiveScreenId] =
    useState<ScreenId>("account-dashboard");
  const [expandedNavigationGroup, setExpandedNavigationGroup] =
    useState<NavigationGroup | null>(null);
  const [isWorkspaceMenuOpen, setIsWorkspaceMenuOpen] = useState(false);
  const workspaceMenuButtonRef = useRef<HTMLButtonElement | null>(null);
  const workspaceDrawerRef = useRef<HTMLElement | null>(null);
  const workspaceDrawerCloseRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (!isWorkspaceMenuOpen) {
      return;
    }

    const drawer = workspaceDrawerRef.current;
    if (!drawer) {
      return;
    }

    const previousBodyOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    workspaceDrawerCloseRef.current?.focus();

    function handleWorkspaceMenuKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        setIsWorkspaceMenuOpen(false);
        return;
      }

      if (event.key !== "Tab") {
        return;
      }

      const activeDrawer = workspaceDrawerRef.current;
      if (!activeDrawer) {
        return;
      }

      const focusableElements = Array.from(
        activeDrawer.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      );
      const firstElement = focusableElements[0];
      const lastElement = focusableElements[focusableElements.length - 1];
      if (!firstElement || !lastElement) {
        return;
      }

      if (!activeDrawer.contains(document.activeElement)) {
        event.preventDefault();
        firstElement.focus();
      } else if (event.shiftKey && document.activeElement === firstElement) {
        event.preventDefault();
        lastElement.focus();
      } else if (!event.shiftKey && document.activeElement === lastElement) {
        event.preventDefault();
        firstElement.focus();
      }
    }

    document.addEventListener("keydown", handleWorkspaceMenuKeyDown);
    return () => {
      document.removeEventListener("keydown", handleWorkspaceMenuKeyDown);
      document.body.style.overflow = previousBodyOverflow;
      workspaceMenuButtonRef.current?.focus();
    };
  }, [isWorkspaceMenuOpen]);
  const [strategies, setStrategies] = useState<Strategy[]>([]);
  const [strategyPolicies, setStrategyPolicies] = useState<StrategyPolicy[]>(
    [],
  );

  function loadAccountResources(accountId: string, token?: string | null) {
    const promise = runAccountResourcesLoad(accountId, token);
    const load = { accountId, promise };
    accountLoadRef.current = load;
    const clear = () => {
      if (accountLoadRef.current === load) {
        accountLoadRef.current = null;
      }
    };
    promise.then(clear, clear);
    return promise;
  }

  async function runAccountResourcesLoad(
    accountId: string,
    token?: string | null,
  ) {
    accountLoadErrorRef.current = null;
    const requestId = ++accountLoadRequestRef.current;
    const sessionGeneration = authSessionGenerationRef.current;
    const progressScope = `${sessionGeneration}:${accountId}`;
    const backtestMutation = backtestMutationRef.current;
    const isCurrentRequest = () =>
      requestId === accountLoadRequestRef.current &&
      isCurrentAuthSessionGeneration(
        sessionGeneration,
        authSessionGenerationRef.current,
      );
    setIsActiveAccountContextReady(false);
    setIsAccountDataLoading(true);
    setIsPortfolioDataLoading(loadedAccountRef.current?.id !== accountId);
    setIsWorkflowReadinessLoading(true);
    setIsRiskChecksLoading(true);
    setDataError("");
    // Only the platform account itself is required; one failing panel request
    // must not block the account context (and with it every mutation).
    const partialFailures: string[] = [];
    function optional<T, F>(
      label: string,
      request: Promise<T>,
      fallback: F,
    ): Promise<T | F> {
      return request.catch((error: unknown) => {
        partialFailures.push(
          `${label}: ${error instanceof Error ? error.message : "request failed"}`,
        );
        return fallback;
      });
    }
    try {
      const connectedAccountRows =
        await portfolioService.loadConnectedAccounts(accountId, token);
      if (!isCurrentRequest()) {
        return;
      }
      setAccountConnectedAccountsState(
        connectedAccountsFromApi(connectedAccountRows),
      );
      setIsPortfolioDataLoading(false);

      const accountRequest = stakesApi.platformAccount(accountId, token).catch(
        (error: unknown) => {
          const message =
            error instanceof Error ? error.message : "request failed";
          partialFailures.push(`account details: ${message}`);
          if (isCurrentRequest()) {
            accountLoadErrorRef.current = message;
            setDataError(`Account details could not be loaded: ${message}`);
          }
          return null;
        },
      );
      void accountRequest.then((account) => {
        if (!isCurrentRequest()) {
          return;
        }
        if (account) {
          setActiveAccountState(account);
          loadedAccountRef.current = account;
          setIsActiveAccountContextReady(
            isResolvedActiveAccountContext(account.id, account.id, false),
          );
        } else if (loadedAccountRef.current?.id === accountId) {
          setIsActiveAccountContextReady(true);
        }
      });

      const portfolioResourcesRequest = optional(
        "portfolio",
        portfolioService.loadPortfolioResources(accountId, token),
        {
          brokerCredentials: [] as BrokerCredential[],
          snapshots: [] as PortfolioSnapshot[],
        },
      );
      void portfolioResourcesRequest.then((portfolioResources) => {
        if (!isCurrentRequest()) {
          return;
        }
        setAccountBrokerCredentialsState(portfolioResources.brokerCredentials);
        setAccountPortfolioSnapshotsState(portfolioResources.snapshots);
        setAccountConnectedAccountsState(
          connectedAccountsFromApi(
            connectedAccountRows,
            portfolioResources.snapshots,
          ),
        );
      });
      const strategiesRequest = optional(
        "strategies",
        stakesApi.strategies(accountId, token),
        [],
      );
      const backtestsRequest = optional(
        "backtests",
        backtestsRequestCache.get(progressScope, () =>
          stakesApi.backtests(accountId, token),
        ),
        [],
      );
      const deploymentsRequest = optional(
        "deployments",
        stakesApi.deployments(accountId, token),
        [],
      );
      const paperOrdersRequest = optional(
        "paper orders",
        stakesApi.paperOrders(accountId, token),
        [],
      );
      const [
        ,
        strategyRows,
        backtestRows,
        deploymentRows,
        paperOrderRows,
      ] = await Promise.all([
        portfolioResourcesRequest,
        strategiesRequest,
        backtestsRequest,
        deploymentsRequest,
        paperOrdersRequest,
      ]);
      if (!isCurrentRequest()) {
        return;
      }
      setStrategies(strategyRows as Strategy[]);
      if (backtestMutation === backtestMutationRef.current) {
        setAccountBacktestsState(backtestRows.map(backtestFromApi));
      }
      setAccountDeploymentsState(
        deploymentRows.length > 0
          ? (deploymentRows as Deployment[])
          : deploymentsFromPaperOrders(paperOrderRows),
      );
      setIsWorkflowReadinessLoading(false);

      const riskChecksRequest = Promise.all([
        stakesApi.riskChecks(accountId, token),
        ...connectedAccountRows.map((connectedAccount) =>
          stakesApi.riskChecks(accountId, token, connectedAccount.id),
        ),
      ])
        .then((riskCheckRows) => riskCheckRows.flat())
        .catch(() => [] as RiskCheck[]);
      void riskChecksRequest.then((riskCheckRows) => {
        if (!isCurrentRequest()) {
          return;
        }
        setAccountRiskChecksState(riskCheckRows);
        setIsRiskChecksLoading(false);
      });

      const portfolioSnapshotHistoryRequest =
        portfolioService.loadPortfolioSnapshotHistory(
          accountId,
          connectedAccountRows.map(
            (connectedAccount) => connectedAccount.id,
          ),
          token,
        );
      void portfolioSnapshotHistoryRequest.then((snapshotHistory) => {
        if (!isCurrentRequest()) {
          return;
        }
        setAccountPortfolioSnapshotHistoryState(snapshotHistory);
      });
      const brokerIntegrationsRequest = stakesApi
        .brokerIntegrations(token)
        .catch(() => defaultBrokerIntegrationSetups);
      const predictionMarketIntegrationsRequest = stakesApi
        .predictionMarketIntegrations(token)
        .catch(() => defaultPredictionMarketIntegrationSetups);
      const predictionMarketSearchRequest = stakesApi
        .predictionMarketSearch(accountId, { limit: 8 }, token)
        .catch(() => null);
      const predictionMarketCredentialReadinessRequest = stakesApi
        .predictionMarketCredentialReadiness(accountId, token)
        .catch(() => null);
      const predictionMarketComplianceGateRequest = stakesApi
        .predictionMarketComplianceGate(accountId, token)
        .catch(() => null);
      const predictionMarketRedemptionGateRequest = stakesApi
        .predictionMarketRedemptionGate(accountId, token)
        .catch(() => null);
      const predictionMarketRiskPolicyRequest = stakesApi
        .predictionMarketRiskPolicy(accountId, token)
        .catch(() => null);
      const predictionMarketStrategyIdeasRequest = stakesApi
        .predictionMarketStrategyIdeas(accountId, token)
        .catch(() => null);
      const predictionMarketOperationsReadinessRequest = stakesApi
        .predictionMarketOperationsReadiness(accountId, token)
        .catch(() => null);
      const predictionMarketRealOrdersRequest = stakesApi
        .predictionMarketRealOrders(accountId, {}, token)
        .catch(() => null);
      const predictionMarketPositionsRequest = stakesApi
        .predictionMarketPositions(accountId, {}, token)
        .catch(() => null);
      const predictionMarketSimulationRequest = stakesApi
        .predictionMarketSimulatedOrderPreviews(accountId, token)
        .catch(() => null);
      const predictionMarketWatchlistRequest = stakesApi
        .predictionMarketWatchlist(accountId, token)
        .catch(() => null);
      const tradeCallsRequest = stakesApi
        .tradeCalls(accountId, token)
        .catch(() => [] as TradeCall[]);
      const executionControlsRequest = stakesApi
        .executionControls(accountId, token)
        .catch(() => null);
      const performanceAttributionRequest = stakesApi
        .performanceAttribution(accountId, token)
        .catch(() => null);
      const releaseGateRequest = stakesApi
        .releaseGates(accountId, token)
        .catch(() => null);
      const pilotEnrollmentRequest = stakesApi
        .pilotEnrollments(accountId, token)
        .then(pilotEnrollmentLoadSucceeded)
        .catch(pilotEnrollmentLoadFailed);
      const [
        users,
        brokerIntegrationRows,
        predictionMarketIntegrationRows,
        predictionMarketSearchRows,
        predictionMarketCredentialReadinessRows,
        predictionMarketComplianceGateRows,
        predictionMarketRedemptionGateRows,
        predictionMarketRiskPolicyRows,
        predictionMarketStrategyIdeaRows,
        predictionMarketOperationsReadinessRows,
        predictionMarketRealOrderRows,
        predictionMarketPositionRows,
        predictionMarketSimulationRows,
        predictionMarketWatchlistRows,
        tradeCallRows,
        automationCyclePage,
        alertRows,
        riskPolicy,
        providerRequestRows,
        settings,
        supportedStrategySymbols,
        retentionPolicy,
        auditRows,
        pilotEnrollmentResult,
        executionControls,
        performanceAttribution,
        releaseGateReadiness,
      ] = await Promise.all([
        optional(
          "account users",
          stakesApi.platformAccountUsers(accountId, token),
          [] as UserProfile[],
        ),
        brokerIntegrationsRequest,
        predictionMarketIntegrationsRequest,
        predictionMarketSearchRequest,
        predictionMarketCredentialReadinessRequest,
        predictionMarketComplianceGateRequest,
        predictionMarketRedemptionGateRequest,
        predictionMarketRiskPolicyRequest,
        predictionMarketStrategyIdeasRequest,
        predictionMarketOperationsReadinessRequest,
        predictionMarketRealOrdersRequest,
        predictionMarketPositionsRequest,
        predictionMarketSimulationRequest,
        predictionMarketWatchlistRequest,
        tradeCallsRequest,
        optional(
          "automation cycles",
          stakesApi.automationCycles(accountId, {}, token),
          { items: [], nextCursor: null, hasMore: false },
        ),
        optional("alerts", stakesApi.alerts(accountId, token), []),
        optional("risk policy", stakesApi.riskPolicy(accountId, token), null),
        optional(
          "provider requests",
          stakesApi.providerRequests(accountId, token),
          [],
        ),
        optional("settings", stakesApi.settings(accountId, token), null),
        optional(
          "supported strategy symbols",
          stakesApi.supportedStrategySymbols(accountId, token),
          null,
        ),
        optional(
          "retention policy",
          stakesApi.retentionPolicy(accountId, token),
          null,
        ),
        optional("audit events", stakesApi.auditEvents(accountId, token), []),
        pilotEnrollmentRequest,
        executionControlsRequest,
        performanceAttributionRequest,
        releaseGateRequest,
      ]);

      if (!isCurrentRequest()) {
        return;
      }

      await accountRequest;
      if (!isCurrentRequest()) {
        return;
      }

      setAccountUsers(users);
      setBrokerIntegrationSetups(brokerIntegrationRows);
      setPredictionMarketIntegrationSetups(predictionMarketIntegrationRows);
      setPredictionMarketSearchState(predictionMarketSearchRows);
      setPredictionMarketCredentialReadinessState(
        predictionMarketCredentialReadinessRows,
      );
      setPredictionMarketComplianceGateState(
        predictionMarketComplianceGateRows,
      );
      setPredictionMarketRedemptionGateState(
        predictionMarketRedemptionGateRows,
      );
      setPredictionMarketRiskPolicyState(predictionMarketRiskPolicyRows);
      setPredictionMarketStrategyIdeasState(predictionMarketStrategyIdeaRows);
      setPredictionMarketOperationsReadinessState(
        predictionMarketOperationsReadinessRows,
      );
      setPredictionMarketDetailState(null);
      setPredictionMarketOrderbookState(null);
      setPredictionMarketRealOrdersState(predictionMarketRealOrderRows);
      setPredictionMarketPositionsState(predictionMarketPositionRows);
      setPredictionMarketSimulationState(predictionMarketSimulationRows);
      setPredictionMarketWatchlistState(predictionMarketWatchlistRows);
      const policyRows = await Promise.all(
        strategyRows.map((strategy) =>
          stakesApi
            .strategyPolicy(accountId, strategy.strategyId, token)
            .catch(() => null),
        ),
      );
      if (!isCurrentRequest()) {
        return;
      }
      setStrategyPolicies(
        policyRows.filter(
          (policy): policy is StrategyPolicy => policy !== null,
        ),
      );
      setAccountTradeCallsState(tradeCallRows);
      setAccountAutomationCyclesState(automationCyclePage.items);
      setAccountAutomationCycleCursorState(automationCyclePage.nextCursor);
      setAccountAutomationCyclesHasMore(automationCyclePage.hasMore);
      setAccountAlertsState(alertRows);
      setAccountRiskPolicyState(riskPolicy);
      setAccountProviderRequestsState(providerRequestRows);
      setAccountSettingsState(settings);
      setAccountSupportedStrategySymbolsState(supportedStrategySymbols);
      setAccountRetentionPolicyState(retentionPolicy);
      setAccountAuditEventsState(auditRows.map(auditEventFromApi));
      setAccountPilotEnrollmentsState(pilotEnrollmentResult.rows);
      setAccountPilotEnrollmentError(pilotEnrollmentResult.error);
      setAccountExecutionControlsState(executionControls);
      setAccountPerformanceAttributionState(performanceAttribution);
      setAccountReleaseGateState(releaseGateReadiness);
      if (partialFailures.length > 0) {
        setDataError(
          `Some account data could not be loaded. ${partialFailures.join("; ")}`,
        );
      }
    } catch (error) {
      if (!isCurrentRequest()) {
        return;
      }
      const message =
        error instanceof Error ? error.message : "Unable to load account data.";
      accountLoadErrorRef.current = message;
      setDataError(message);
      setIsRiskChecksLoading(false);
      if (
        shouldKeepLoadedAccountOnRefreshFailure(
          accountId,
          loadedAccountRef.current?.id ?? null,
        )
      ) {
        setIsActiveAccountContextReady(true);
        return;
      }
      setActiveAccountState(null);
      loadedAccountRef.current = null;
      setAccountUsers([]);
      setAccountConnectedAccountsState([]);
      setAccountPilotEnrollmentError("");
      setPredictionMarketIntegrationSetups(
        defaultPredictionMarketIntegrationSetups,
      );
      setPredictionMarketSearchState(null);
      setPredictionMarketCredentialReadinessState(null);
      setPredictionMarketComplianceGateState(null);
      setPredictionMarketRedemptionGateState(null);
      setPredictionMarketRiskPolicyState(null);
      setPredictionMarketStrategyIdeasState(null);
      setPredictionMarketOperationsReadinessState(null);
      setPredictionMarketDetailState(null);
      setPredictionMarketOrderbookState(null);
      setPredictionMarketRealOrdersState(null);
      setPredictionMarketPositionsState(null);
      setPredictionMarketSimulationState(null);
      setPredictionMarketWatchlistState(null);
      setAccountBrokerCredentialsState([]);
      setAccountPortfolioSnapshotsState([]);
      setAccountPortfolioSnapshotHistoryState([]);
      setStrategies([]);
      setStrategyPolicies([]);
      setAccountBacktestsState([]);
      setAccountTradeCallsState([]);
      setAccountDeploymentsState([]);
      setAccountAutomationCyclesState([]);
      setAccountAutomationCycleCursorState(null);
      setAccountAutomationCyclesHasMore(false);
      setIsLoadingMoreAutomationCycles(false);
      setAccountJobsState([]);
      setIsPollingProgress(false);
      setProgressLastUpdatedAt("");
      setProgressPollError("");
      setAccountAlertsState([]);
      setAccountRiskPolicyState(null);
      setAccountSupportedStrategySymbolsState(null);
      setAccountRiskChecksState([]);
      setAccountProviderRequestsState([]);
      setAccountSettingsState(null);
      setAccountRetentionPolicyState(null);
      setAccountAuditEventsState([]);
      setAccountPilotEnrollmentsState([]);
      setAccountExecutionControlsState(null);
      setAccountPerformanceAttributionState(null);
      setAccountReleaseGateState(null);
      setIsActiveAccountContextReady(false);
    } finally {
      if (isCurrentRequest()) {
        setIsAccountDataLoading(false);
        setIsPortfolioDataLoading(false);
        setIsWorkflowReadinessLoading(false);
      }
    }
  }

  async function handleManualPaperOrder(request: ManualPaperOrderRequest) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return false;
    try {
      await stakesApi.manualPaperOrder(
        mutationAccount.id,
        request,
        sessionToken,
      );
      await loadAccountResources(mutationAccount.id, sessionToken);
      return true;
    } catch (error) {
      setDataError(
        error instanceof Error ? error.message : "Manual paper action failed.",
      );
      return false;
    }
  }

  async function loadOlderAutomationCycles() {
    if (
      !activeAccountState ||
      !accountAutomationCycleCursorState ||
      isLoadingMoreAutomationCycles
    ) {
      return;
    }
    const requestId = accountLoadRequestRef.current;
    const sessionGeneration = authSessionGenerationRef.current;
    const isCurrentRequest = () =>
      requestId === accountLoadRequestRef.current &&
      isCurrentAuthSessionGeneration(
        sessionGeneration,
        authSessionGenerationRef.current,
      );
    const accountId = activeAccountState.id;
    setIsLoadingMoreAutomationCycles(true);
    try {
      const page = await stakesApi.automationCycles(
        accountId,
        { cursor: accountAutomationCycleCursorState },
        sessionToken,
      );
      if (!isCurrentRequest()) {
        return;
      }
      setAccountAutomationCyclesState((current) =>
        appendAutomationCyclePage(current, page),
      );
      setAccountAutomationCycleCursorState(page.nextCursor);
      setAccountAutomationCyclesHasMore(page.hasMore);
    } catch (error) {
      if (!isCurrentRequest()) {
        return;
      }
      setDataError(
        error instanceof Error
          ? error.message
          : "Unable to load older automation cycles.",
      );
    } finally {
      if (isCurrentRequest()) {
        setIsLoadingMoreAutomationCycles(false);
      }
    }
  }

  async function handleEmergencyStop(request: EmergencyStopRequest) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return false;
    try {
      await stakesApi.updateEmergencyStop(
        mutationAccount.id,
        request,
        sessionToken,
      );
      await loadAccountResources(mutationAccount.id, sessionToken);
      return true;
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Emergency stop update failed.",
      );
      return false;
    }
  }

  async function handleReleaseGateSignoff(reason: string) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return;
    try {
      const readiness = await stakesApi.signOffReleaseGates(
        mutationAccount.id,
        { confirmed: true, reason },
        sessionToken,
      );
      setAccountReleaseGateState(readiness);
      await loadAccountResources(mutationAccount.id, sessionToken);
    } catch (error) {
      const message =
        error instanceof Error
          ? error.message
          : "Release-gate sign-off failed.";
      await loadAccountResources(mutationAccount.id, sessionToken);
      setDataError(message);
      throw error;
    }
  }

  async function handleCancelPaperOrder(
    paperOrderId: string,
    request: PaperOrderActionRequest,
  ) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return false;
    try {
      await stakesApi.cancelPaperOrder(
        mutationAccount.id,
        paperOrderId,
        request,
        sessionToken,
      );
      await loadAccountResources(mutationAccount.id, sessionToken);
      return true;
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Paper order cancellation failed.",
      );
      return false;
    }
  }

  async function handlePaperOrderRecoveryAction(
    recoveryId: string,
    action: "retry" | "confirm" | "cancel" | "resolve",
    request: PaperOrderActionRequest,
  ) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return false;
    try {
      const recoveryRequest = {
        retry: stakesApi.retryPaperOrderRecovery,
        confirm: stakesApi.confirmPaperOrderRecovery,
        cancel: stakesApi.cancelPaperOrderRecovery,
        resolve: stakesApi.resolvePaperOrderRecovery,
      }[action];
      await recoveryRequest(
        mutationAccount.id,
        recoveryId,
        request,
        sessionToken,
      );
      await loadAccountResources(mutationAccount.id, sessionToken);
      return true;
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Paper-order recovery action failed.",
      );
      return false;
    }
  }

  async function handleReplacePaperOrder(
    paperOrderId: string,
    request: PaperOrderReplaceRequest,
  ) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return false;
    try {
      await stakesApi.replacePaperOrder(
        mutationAccount.id,
        paperOrderId,
        request,
        sessionToken,
      );
      await loadAccountResources(mutationAccount.id, sessionToken);
      return true;
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Paper order replacement failed.",
      );
      return false;
    }
  }

  function loadAuthenticatedUser(
    token: string | null,
    authUserId: string | null = null,
  ): Promise<void> {
    return authHydration.run(token, async () => {
      const sessionGeneration = ++authSessionGenerationRef.current;
      activeAccountSwitchRequestRef.current = invalidateActiveAccountSwitches(
        activeAccountSwitchRequestRef.current,
      );
      setIsActiveAccountContextReady(false);
      const [me, nextProfile, nextAccounts] = await Promise.all([
        stakesApi.me(token),
        stakesApi.profile(token),
        stakesApi.accounts(token),
      ]);
      if (
        !isCurrentAuthSessionGeneration(
          sessionGeneration,
          authSessionGenerationRef.current,
        ) ||
        authSessionTokenRef.current !== token
      ) {
        return;
      }
      setSessionToken(token);
      setProfile({
        ...nextProfile,
        activePlatformAccountId: me.activePlatformAccountId,
      });
      setProfileType(nextProfile.profileType);
      setAccountRows(nextAccounts);
      setIsAccountDataLoading(true);
      setIsPortfolioDataLoading(true);
      setIsWorkflowReadinessLoading(true);
      setIsRiskChecksLoading(true);
      setActiveAccountState(null);
      loadedAccountRef.current = null;
      setIsLoggedIn(true);
      setActiveScreenId("account-dashboard");
      hydratedAuthUserIdRef.current = authUserId;
    });
  }

  async function handleLogin(email: string, password: string) {
    setAuthError("");
    const supabase = getSupabaseClient();
    let token: string | null = null;
    let authUserId: string | null = null;

    if (supabase) {
      const { data, error } = await supabase.auth.signInWithPassword({
        email,
        password,
      });
      if (error) {
        throw new Error(error.message);
      }
      token = data.session?.access_token ?? null;
      authUserId = data.session?.user.id ?? null;
    } else {
      token = process.env.NEXT_PUBLIC_LOCAL_API_AUTH_TOKEN ?? null;
      if (!token) {
        throw new Error("Supabase Auth or a local API auth token is required.");
      }
    }

    authSessionTokenRef.current = token;
    await loadAuthenticatedUser(token, authUserId);
  }

  async function handleCreateAccount(email: string, password: string) {
    setAuthError("");
    const supabase = getSupabaseClient();
    if (!supabase) {
      throw new Error("Supabase Auth is required to create accounts.");
    }

    const { data, error } = await supabase.auth.signUp({
      email,
      password,
      options: {
        emailRedirectTo: getAuthRedirectUrl(),
      },
    });
    if (error) {
      throw new Error(error.message);
    }

    const token = data.session?.access_token ?? null;
    if (token) {
      authSessionTokenRef.current = token;
      await loadAuthenticatedUser(token, data.session?.user.id ?? null);
      return undefined;
    }

    return "Account created. Check your email to confirm it before signing in.";
  }

  async function handleGoogleLogin() {
    setAuthError("");
    const supabase = getSupabaseClient();
    if (!supabase) {
      throw new Error("Supabase Auth is required for Google login.");
    }

    const { error } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: {
        redirectTo: getAuthRedirectUrl(),
      },
    });
    if (error) {
      throw new Error(error.message);
    }
  }

  useEffect(() => {
    const supabase = getSupabaseClient();
    if (!supabase) {
      setIsRestoringSession(false);
      return;
    }

    let isCurrent = true;
    const initialSessionGeneration = authSessionGenerationRef.current;
    let restoredSessionToken: string | null | undefined;

    supabase.auth
      .getSession()
      .then(async ({ data, error }) => {
        if (!isCurrent) {
          return;
        }
        if (error) {
          if (initialSessionGeneration === authSessionGenerationRef.current) {
            setAuthError(
              error instanceof Error
                ? error.message
                : "Unable to restore your session.",
            );
          }
          setIsRestoringSession(false);
          return;
        }
        const token = data.session?.access_token ?? null;
        restoredSessionToken = token;
        if (token) {
          if (
            !isCurrentAuthSessionGeneration(
              initialSessionGeneration,
              authSessionGenerationRef.current,
            ) ||
            !mayStartAuthSessionHydration(token, authSessionTokenRef.current)
          ) {
            if (isCurrent) {
              setIsRestoringSession(false);
            }
            return;
          }
          authSessionTokenRef.current = token;
          await loadAuthenticatedUser(token, data.session?.user.id ?? null);
        }
        if (isCurrent) {
          setIsRestoringSession(false);
        }
      })
      .catch((error) => {
        const isCurrentSession =
          restoredSessionToken === undefined
            ? initialSessionGeneration === authSessionGenerationRef.current
            : authSessionTokenRef.current === restoredSessionToken;
        if (isCurrent && isCurrentSession) {
          setAuthError(
            error instanceof Error
              ? error.message
              : "Unable to restore your session.",
          );
          setIsRestoringSession(false);
        }
      });

    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((event, session) => {
      if (event === "SIGNED_OUT") {
        authSessionGenerationRef.current += 1;
        authSessionTokenRef.current = null;
        hydratedAuthUserIdRef.current = null;
        loadedAccountRef.current = null;
        jobsRequestCache.clear();
        backtestsRequestCache.clear();
        authHydration.reset();
        setAuthError("");
        activeAccountSwitchRequestRef.current = invalidateActiveAccountSwitches(
          activeAccountSwitchRequestRef.current,
        );
        setIsLoggedIn(false);
        setSessionToken(null);
        setProfile(null);
        setIsAccountDataLoading(false);
        setIsPortfolioDataLoading(false);
        setIsWorkflowReadinessLoading(false);
        setIsRiskChecksLoading(false);
        setIsActiveAccountContextReady(false);
        setStrategies([]);
        setAccountBrokerCredentialsState([]);
        setIsPollingProgress(false);
        setProgressLastUpdatedAt("");
        setProgressPollError("");
        return;
      }

      const token = session?.access_token ?? null;
      const authUserId = session?.user.id ?? null;
      if (event === "TOKEN_REFRESHED" && token) {
        authSessionTokenRef.current = token;
        setSessionToken(token);
        if (shouldHydrateAuthSessionEvent(event, authHydration.hasInFlight())) {
          void loadAuthenticatedUser(token, authUserId).catch((error) => {
            if (
              isCurrent &&
              shouldEndAuthSessionRestore(token, authSessionTokenRef.current)
            ) {
              setAuthError(
                error instanceof Error
                  ? error.message
                  : "Unable to load your account after token refresh.",
              );
              setIsRestoringSession(false);
            }
          });
        }
        return;
      }

      if (event === "SIGNED_IN" && token) {
        authSessionTokenRef.current = token;
        if (
          !shouldHydrateAuthSessionEvent(
            event,
            authHydration.hasInFlight(),
            isHydratedAuthUser(authUserId, hydratedAuthUserIdRef.current),
          )
        ) {
          setSessionToken(token);
          return;
        }
        void loadAuthenticatedUser(token, authUserId).catch((error) => {
          if (isCurrent && authSessionTokenRef.current === token) {
            setAuthError(
              error instanceof Error
                ? error.message
                : "Unable to load your account after sign in.",
            );
          }
        });
      }
    });

    return () => {
      isCurrent = false;
      subscription.unsubscribe();
    };
  }, []);

  useEffect(() => {
    if (!isLoggedIn || !profile) {
      setIsAccountDataLoading(false);
      setIsPortfolioDataLoading(false);
      setIsWorkflowReadinessLoading(false);
      setIsRiskChecksLoading(false);
      setIsPollingProgress(false);
      return;
    }

    const accountId = resolveActiveAccountId(profile.activePlatformAccountId);

    // Token refreshes must not reload or unmount screens, so the latest token is
    // read from the ref instead of being an effect dependency.
    if (accountId) {
      void loadAccountResources(accountId, authSessionTokenRef.current);
    } else {
      setActiveAccountState(null);
      loadedAccountRef.current = null;
      setIsActiveAccountContextReady(false);
      setIsAccountDataLoading(false);
      setIsPortfolioDataLoading(false);
      setIsWorkflowReadinessLoading(false);
      setIsRiskChecksLoading(false);
    }
  }, [isLoggedIn, profile]);

  useEffect(() => {
    if (!isLoggedIn || !profile) {
      return;
    }

    const accountId = resolveActiveAccountId(profile.activePlatformAccountId);

    if (!accountId) {
      setIsPollingProgress(false);
      return;
    }

    const resolvedAccountId = accountId;
    const sessionGeneration = authSessionGenerationRef.current;
    const progressScope = `${sessionGeneration}:${resolvedAccountId}`;
    let isCurrent = true;

    async function pollProgress(refresh = false) {
      setIsPollingProgress(true);
      const backtestMutation = backtestMutationRef.current;
      const token = authSessionTokenRef.current;
      const [jobResult, backtestResult] = await Promise.allSettled([
        jobsRequestCache.get(
          progressScope,
          () => stakesApi.jobs(resolvedAccountId, token),
          { refresh },
        ),
        backtestsRequestCache.get(
          progressScope,
          () => stakesApi.backtests(resolvedAccountId, token),
          { refresh },
        ),
      ]);
      if (
        !isCurrent ||
        !isCurrentAuthSessionGeneration(
          sessionGeneration,
          authSessionGenerationRef.current,
        )
      ) {
        return;
      }

      const pollErrors: string[] = [];
      if (jobResult.status === "fulfilled") {
        setAccountJobsState(jobResult.value as Job[]);
      } else {
        pollErrors.push(
          `Job status: ${jobResult.reason instanceof Error ? jobResult.reason.message : "request failed"}`,
        );
      }
      if (backtestResult.status === "fulfilled") {
        if (backtestMutation === backtestMutationRef.current) {
          setAccountBacktestsState(backtestResult.value.map(backtestFromApi));
        }
      } else {
        pollErrors.push(
          `Backtest results: ${backtestResult.reason instanceof Error ? backtestResult.reason.message : "request failed"}`,
        );
      }
      if (pollErrors.length < 2) {
        setProgressLastUpdatedAt(new Date().toISOString());
      }
      setProgressPollError(pollErrors.join(" · "));
      if (isCurrent) {
        setIsPollingProgress(false);
      }
    }

    void pollProgress();
    const intervalId = window.setInterval(() => pollProgress(true), 15000);

    return () => {
      isCurrent = false;
      window.clearInterval(intervalId);
    };
  }, [isLoggedIn, profile]);

  // Show login screen if not logged in
  if (isRestoringSession) {
    return (
      <div className="login-shell">
        <div className="app-shell">
          <div className="login-surface">
            <header>
              <div className="login-kicker">Internal Platform</div>
              <h1>Stakes</h1>
              <p>Restoring session...</p>
            </header>
          </div>
        </div>
      </div>
    );
  }

  if (!isLoggedIn || !profile) {
    return (
      <LoginScreen
        authError={authError}
        isSupabaseConfigured={getSupabaseClient() !== null}
        onCreateAccount={handleCreateAccount}
        onGoogleLogin={handleGoogleLogin}
        onLogin={handleLogin}
      />
    );
  }

  const platformAccountRows = accountRows;
  const activeAccountId = resolveActiveAccountId(
    profile.activePlatformAccountId,
  );
  const activeAccount =
    activeAccountState?.id === activeAccountId ? activeAccountState : undefined;
  const accountForPortfolio =
    activeAccount ??
    accountRows.find((account) => account.id === activeAccountId);

  function getActiveAccountForMutation(): PlatformAccountView | null {
    if (
      !isActiveAccountContextReady ||
      !activeAccountState ||
      !activeAccountId
    ) {
      return null;
    }
    return activeAccountState.id === activeAccountId
      ? activeAccountState
      : null;
  }

  // Broker onboarding waits for (or retries) the account load instead of
  // failing while the form is filled in before account data has settled.
  async function resolveActiveAccountForOnboarding(): Promise<PlatformAccountView> {
    const readyAccount = getActiveAccountForMutation();
    if (readyAccount) {
      return readyAccount;
    }
    if (!activeAccountId) {
      throw new Error(
        "No platform account is active for your user. Select an account in the sidebar, or ask an admin for access.",
      );
    }
    const pendingLoad =
      accountLoadRef.current?.accountId === activeAccountId
        ? accountLoadRef.current.promise
        : loadAccountResources(activeAccountId, authSessionTokenRef.current);
    await pendingLoad;
    const loadedAccount = loadedAccountRef.current;
    if (loadedAccount?.id === activeAccountId) {
      return loadedAccount;
    }
    const loadError = accountLoadErrorRef.current;
    throw new Error(
      loadError
        ? `Account data could not be loaded, so nothing was stored: ${loadError}`
        : "Account data is still loading. Try again in a moment.",
    );
  }

  function getActiveAccountForBrokerMutation(
    credential: BrokerCredential,
  ): PlatformAccountView | null {
    if (!activeAccountId || credential.platformAccountId !== activeAccountId) {
      return null;
    }
    return activeAccountState?.id === activeAccountId
      ? activeAccountState
      : null;
  }

  const contextKillSwitch = activeAccount?.killSwitch ?? "unknown";
  const contextKillSwitchTone =
    activeAccount?.killSwitch === "inactive" ? "good" : "warn";
  const accountConnectedAccounts = accountConnectedAccountsState.filter(
    (account) => account.platformAccountId === activeAccountId,
  );
  // Strategy, decision, and execution screens act on the paper trading account;
  // Schwab and Robinhood routes are read-only and cannot take paper orders.
  const paperTradingConnectedAccount = accountConnectedAccounts.find(
    (account) => account.provider === "Alpaca" && account.kind === "paper",
  );
  const accountBrokerCredentials = accountBrokerCredentialsState.filter(
    (credential) => credential.platformAccountId === activeAccountId,
  );
  const accountStrategies = strategies.filter(
    (strategy) =>
      strategy.platformAccountId === activeAccountId &&
      strategy.lifecycle !== "retired",
  );
  const accountStrategyPolicies = strategyPolicies.filter(
    (policy) => policy.platformAccountId === activeAccountId,
  );
  const accountBacktests = accountBacktestsState.filter(
    (backtest) => backtest.platformAccountId === activeAccountId,
  );
  const accountTradeCalls = accountTradeCallsState.filter(
    (tradeCall) => tradeCall.platformAccountId === activeAccountId,
  );
  const accountDeployments = accountDeploymentsState.filter(
    (deployment) => deployment.platformAccountId === activeAccountId,
  );
  const accountAuditEvents = accountAuditEventsState.filter(
    (event) => event.platformAccountId === activeAccountId,
  );
  const accountPilotEnrollments = accountPilotEnrollmentsState.filter(
    (enrollment) => enrollment.platformAccountId === activeAccountId,
  );
  const accountJobs = accountJobsState.filter(
    (job) => job.platformAccountId === activeAccountId,
  );
  const accountAlerts = accountAlertsState.filter(
    (alert) => alert.platformAccountId === activeAccountId,
  );
  const accountRiskChecks = accountRiskChecksState.filter(
    (riskCheck) => riskCheck.platformAccountId === activeAccountId,
  );
  const accountPortfolioSnapshots = accountPortfolioSnapshotsState.filter(
    (snapshot) => snapshot.platformAccountId === activeAccountId,
  );
  const accountPortfolioSnapshotHistory =
    accountPortfolioSnapshotHistoryState.filter(
      (snapshot) => snapshot.platformAccountId === activeAccountId,
    );
  const accountPerformanceAttribution =
    accountPerformanceAttributionState?.platformAccountId === activeAccountId
      ? accountPerformanceAttributionState
      : null;
  const accountProviderRequests = accountProviderRequestsState.filter(
    (request) => request.platformAccountId === activeAccountId,
  );
  const activeTemplate =
    screenTemplates.find((screen) => screen.id === activeScreenId) ??
    screenTemplates[0];

  const latestBacktest = accountBacktests[0];
  const profileScreenId: ScreenId =
    profileType === "admin" ? "admin-profile" : "regular-profile";
  const hasBrokerRoute =
    accountConnectedAccounts.length > 0 || accountBrokerCredentials.length > 0;
  const hasValidatedBrokerRoute =
    accountConnectedAccounts.some(
      (account) =>
        account.syncStatus === "synced" ||
        account.freshness === "fresh" ||
        account.reconciliationStatus === "reconciled",
    ) ||
    accountBrokerCredentials.some(
      (credential) => credential.readinessStatus === "validated",
    );
  const hasSyncedBalances =
    accountPortfolioSnapshots.length > 0 ||
    accountConnectedAccounts.some(
      (account) =>
        account.syncStatus === "synced" || account.freshness === "fresh",
    );
  const hasValidatedStrategy = accountStrategies.some(
    (strategy) => getStrategyValidationStatus(strategy) === "validated",
  );
  const hasCompletedBacktest = accountBacktests.some(
    (backtest) => backtest.status === "completed",
  );
  const hasRiskChecks = accountRiskChecks.length > 0;
  const hasRiskGatePass = hasRiskChecks
    ? accountRiskChecks.every((riskCheck) => riskCheck.status === "passed")
    : false;
  const hasApprovedPreview = accountDeployments.some(
    (deployment) => deployment.previewStatus === "approved",
  );
  const paperOrderCount = accountDeployments.reduce(
    (count, deployment) => count + deployment.paperOrders.length,
    0,
  );
  const readinessItems: WorkflowReadinessItem[] = [
    {
      id: "account",
      label: "Account context",
      description: accountForPortfolio
        ? accountForPortfolio.name
        : "No account selected.",
      status: accountForPortfolio ? "complete" : "blocked",
      statusLabel: accountForPortfolio ? "selected" : "missing",
      targetScreen: profileScreenId,
      actionLabel: "Review access",
    },
    {
      id: "broker-route",
      label: "Broker route",
      description: hasBrokerRoute
        ? `${accountConnectedAccounts.length + accountBrokerCredentials.length} route source configured.`
        : "Add a broker route before balances or execution can proceed.",
      status: hasBrokerRoute ? "complete" : "blocked",
      statusLabel: hasBrokerRoute ? "configured" : "required",
      targetScreen: "connected-accounts",
      actionLabel: "Open accounts",
    },
    {
      id: "broker-validation",
      label: "Route validation",
      description: hasValidatedBrokerRoute
        ? "A synced or validated route is available."
        : "Validate the broker route before relying on balances.",
      status: hasValidatedBrokerRoute
        ? "complete"
        : hasBrokerRoute
          ? "blocked"
          : "pending",
      statusLabel: hasValidatedBrokerRoute ? "validated" : "not validated",
      targetScreen: "connected-accounts",
      actionLabel: "Validate route",
    },
    {
      id: "balances",
      label: "Balances synced",
      description: hasSyncedBalances
        ? "Portfolio balances and holdings are available."
        : "Sync balances to unlock allocation and guardrail review.",
      status: hasSyncedBalances
        ? "complete"
        : hasValidatedBrokerRoute
          ? "blocked"
          : "pending",
      statusLabel: hasSyncedBalances ? "synced" : "needs sync",
      targetScreen: "portfolio-snapshots",
      actionLabel: "View snapshots",
    },
    {
      id: "strategy",
      label: "Strategy validation",
      description: hasValidatedStrategy
        ? `${accountStrategies.length} strategy version${accountStrategies.length === 1 ? "" : "s"} loaded.`
        : "Create or validate a strategy version before backtesting.",
      status: hasValidatedStrategy ? "complete" : "blocked",
      statusLabel: hasValidatedStrategy ? "validated" : "required",
      targetScreen: "research-management",
      actionLabel: "Open research",
    },
    {
      id: "backtest",
      label: "Backtest",
      description: hasCompletedBacktest
        ? `${accountBacktests.length} backtest run${accountBacktests.length === 1 ? "" : "s"} available.`
        : "Run a deterministic backtest before previewing orders.",
      status: hasCompletedBacktest
        ? "complete"
        : hasValidatedStrategy
          ? "blocked"
          : "pending",
      statusLabel: hasCompletedBacktest ? "complete" : "required",
      targetScreen: "backtest-lab",
      actionLabel: "Open backtests",
    },
    {
      id: "confidence",
      label: "Confidence threshold",
      description: "A calibrated investment confidence score is not available.",
      status: hasCompletedBacktest ? "blocked" : "pending",
      statusLabel: "unavailable",
      targetScreen: "confidence-center",
      actionLabel: "Review confidence",
    },
    {
      id: "risk",
      label: "Risk gates",
      description: isRiskChecksLoading
        ? "Risk gates are being evaluated."
        : hasRiskGatePass
          ? "Current evaluated risk gates are passing."
          : hasRiskChecks
            ? "One or more evaluated risk gates are blocked."
            : "Risk gates have not returned evaluated checks.",
      status: isRiskChecksLoading
        ? "pending"
        : hasRiskGatePass
          ? "complete"
          : hasRiskChecks
            ? "blocked"
            : "pending",
      statusLabel: isRiskChecksLoading
        ? "evaluating"
        : hasRiskGatePass
          ? "passed"
          : hasRiskChecks
            ? "blocked"
            : "not evaluated",
      targetScreen: "risk-guardrails",
      actionLabel: "Review risk",
    },
    {
      id: "preview",
      label: "Order preview",
      description: hasApprovedPreview
        ? "A paper order preview is approved."
        : "Generate and pass preview gates before approval.",
      status: hasApprovedPreview
        ? "complete"
        : hasRiskGatePass
          ? "blocked"
          : "pending",
      statusLabel: hasApprovedPreview ? "approved" : "not approved",
      targetScreen: "order-preview",
      actionLabel: "Open preview",
    },
    {
      id: "orders",
      label: "Paper order",
      description:
        paperOrderCount > 0
          ? `${paperOrderCount} paper order${paperOrderCount === 1 ? "" : "s"} submitted.`
          : "No paper order has been submitted yet.",
      status:
        paperOrderCount > 0
          ? "complete"
          : hasApprovedPreview
            ? "blocked"
            : "pending",
      statusLabel: paperOrderCount > 0 ? "submitted" : "not submitted",
      targetScreen: "paper-orders",
      actionLabel: "View orders",
    },
  ];
  const visibleScreens = screenTemplates.filter((screen) => {
    if (screen.id === "login") return false;
    if (profileType === "admin") {
      return screen.id !== "regular-profile";
    }
    return screen.id !== "admin-profile";
  });
  const primaryScreenIds: Record<NavigationGroup, ScreenId> = {
    Portfolio: "account-dashboard",
    Research: "research-management",
    Execution: "execution-management",
    Operations: "operations-management",
  };
  const navigationScreens = visibleScreens.filter(
    (screen): screen is ScreenTemplate & { group: NavigationGroup } =>
      screen.group !== "Access",
  );
  const groupedNavigationScreens = navigationGroupOrder
    .map((group) => {
      const screens = navigationScreens.filter(
        (screen) => screen.group === group,
      );
      const primaryScreen =
        screens.find((screen) => screen.id === primaryScreenIds[group]) ??
        screens[0];
      return {
        group,
        isActive: screens.some((screen) => screen.id === activeScreenId),
        primaryScreen,
        screens,
      };
    })
    .filter(
      (navigationGroup) =>
        navigationGroup.primaryScreen !== undefined &&
        navigationGroup.screens.length > 0,
    );
  const activeNavigationGroup =
    activeTemplate?.group !== "Access" ? activeTemplate?.group : null;
  const activeJourney = activeNavigationGroup
    ? navigationJourney[activeNavigationGroup]
    : null;
  const nextNavigationGroup =
    activeNavigationGroup === null
      ? null
      : navigationGroupOrder[
          (navigationGroupOrder.indexOf(activeNavigationGroup) + 1) %
            navigationGroupOrder.length
        ];
  const nextNavigationScreen = nextNavigationGroup
    ? groupedNavigationScreens.find(
        (navigationGroup) => navigationGroup.group === nextNavigationGroup,
      )?.primaryScreen
    : undefined;
  const profileDisplayName =
    profile.displayName?.trim() || profile.email || "User";
  const profileInitial = profileDisplayName.slice(0, 1).toUpperCase();

  function changeProfile(nextProfileType: ProfileType) {
    setProfileType(nextProfileType);
    if (
      nextProfileType === "regular_user" &&
      activeScreenId === "admin-profile"
    ) {
      setActiveScreenId("regular-profile");
    }
    if (nextProfileType === "admin" && activeScreenId === "regular-profile") {
      setActiveScreenId("admin-profile");
    }
  }

  async function changeActiveAccount(accountId: string) {
    const requestId = ++activeAccountSwitchRequestRef.current;
    const previousAccountId = profile?.activePlatformAccountId ?? null;
    setActiveAccountState(null);
    loadedAccountRef.current = null;
    setIsActiveAccountContextReady(false);
    setIsAccountDataLoading(true);
    setIsPortfolioDataLoading(true);
    setIsWorkflowReadinessLoading(true);
    setIsRiskChecksLoading(true);
    setDataError("");
    try {
      const me = await stakesApi.setActiveAccount(accountId, sessionToken);
      if (
        !shouldApplyActiveAccountSwitchResponse(
          requestId,
          activeAccountSwitchRequestRef.current,
        )
      ) {
        return;
      }
      const effectiveAccountId = me.activePlatformAccountId ?? "";
      setProfile((current) =>
        current
          ? { ...current, activePlatformAccountId: effectiveAccountId || null }
          : current,
      );
    } catch (error) {
      if (
        !shouldApplyActiveAccountSwitchResponse(
          requestId,
          activeAccountSwitchRequestRef.current,
        )
      ) {
        return;
      }
      setProfile((current) =>
        current
          ? { ...current, activePlatformAccountId: previousAccountId }
          : current,
      );
      if (!previousAccountId) {
        setIsAccountDataLoading(false);
        setIsPortfolioDataLoading(false);
        setIsWorkflowReadinessLoading(false);
        setIsRiskChecksLoading(false);
      }
      setDataError(
        error instanceof Error
          ? error.message
          : "Unable to switch active account.",
      );
    }
  }

  function handleNavigate(nextScreenId: ScreenId) {
    setActiveScreenId(nextScreenId);
    setIsWorkspaceMenuOpen(false);
    setExpandedNavigationGroup(null);
  }

  async function handleSignOut() {
    authSessionGenerationRef.current += 1;
    authSessionTokenRef.current = null;
    hydratedAuthUserIdRef.current = null;
    loadedAccountRef.current = null;
    jobsRequestCache.clear();
    backtestsRequestCache.clear();
    authHydration.reset();
    activeAccountSwitchRequestRef.current = invalidateActiveAccountSwitches(
      activeAccountSwitchRequestRef.current,
    );
    await getSupabaseClient()?.auth.signOut({ scope: "local" });
    setIsLoggedIn(false);
    setSessionToken(null);
    setProfile(null);
    setIsAccountDataLoading(false);
    setIsPortfolioDataLoading(false);
    setIsWorkflowReadinessLoading(false);
    setIsRiskChecksLoading(false);
    setIsActiveAccountContextReady(false);
    setStrategies([]);
    setAccountTradeCallsState([]);
    setAccountBrokerCredentialsState([]);
  }

  async function searchPredictionMarkets(
    query: string,
    status: PredictionMarketStatus | null,
    filters: Omit<
      PredictionMarketSearchParams,
      "query" | "status" | "limit"
    > = {},
  ) {
    if (!activeAccount) return;
    const response = await stakesApi.predictionMarketSearch(
      activeAccount.id,
      { query: query.trim(), status, ...filters, limit: 8 },
      sessionToken,
    );
    setPredictionMarketSearchState(response);
  }

  async function loadPredictionMarketDetail(marketId: string) {
    if (!activeAccount) return;
    const response = await stakesApi.predictionMarketDetail(
      activeAccount.id,
      marketId,
      sessionToken,
    );
    setPredictionMarketDetailState(response);
  }

  async function createPredictionMarketMetadataSyncGate(marketId: string) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return null;
    return stakesApi.createPredictionMarketMetadataSyncGate(
      mutationAccount.id,
      marketId,
      sessionToken,
    );
  }

  async function loadPredictionMarketOrderbook(marketId: string) {
    if (!activeAccount) return;
    const response = await stakesApi.predictionMarketOrderbook(
      activeAccount.id,
      marketId,
      sessionToken,
    );
    setPredictionMarketOrderbookState(response);
  }

  async function createPredictionMarketOrderbookSyncGate(marketId: string) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return null;
    return stakesApi.createPredictionMarketOrderbookSyncGate(
      mutationAccount.id,
      marketId,
      sessionToken,
    );
  }

  async function createPredictionMarketSimulatedOrderPreview(
    body: CreatePredictionMarketSimulatedOrderPreviewRequest,
  ) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return;
    const response =
      await stakesApi.createPredictionMarketSimulatedOrderPreview(
        mutationAccount.id,
        body,
        sessionToken,
      );
    setPredictionMarketSimulationState(response);
  }

  async function createPredictionMarketRiskEvaluation(
    body: CreatePredictionMarketRiskEvaluationRequest,
  ) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return null;
    return stakesApi.createPredictionMarketRiskEvaluation(
      mutationAccount.id,
      body,
      sessionToken,
    );
  }

  async function createPredictionMarketPositionSyncGate() {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return null;
    return stakesApi.createPredictionMarketPositionSyncGate(
      mutationAccount.id,
      sessionToken,
    );
  }

  async function createPredictionMarketResolutionSyncGate() {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return null;
    return stakesApi.createPredictionMarketResolutionSyncGate(
      mutationAccount.id,
      sessionToken,
    );
  }

  async function createPredictionMarketRealOrderPreviewGate(
    body: CreatePredictionMarketRealOrderPreviewRequest,
  ) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return null;
    return stakesApi.createPredictionMarketRealOrderPreviewGate(
      mutationAccount.id,
      body,
      sessionToken,
    );
  }

  async function createPredictionMarketRealOrderSubmitGate(
    body: CreatePredictionMarketRealOrderSubmitRequest,
  ) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return null;
    return stakesApi.createPredictionMarketRealOrderSubmitGate(
      mutationAccount.id,
      body,
      sessionToken,
    );
  }

  async function createPredictionMarketRealOrderCancelGate(orderId: string) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return null;
    return stakesApi.createPredictionMarketRealOrderCancelGate(
      mutationAccount.id,
      orderId,
      sessionToken,
    );
  }

  async function createPredictionMarketRealOrderReconciliationGate() {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return null;
    return stakesApi.createPredictionMarketRealOrderReconciliationGate(
      mutationAccount.id,
      sessionToken,
    );
  }

  async function addPredictionMarketWatchlistItem(marketId: string) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return;
    const response = await stakesApi.addPredictionMarketWatchlistItem(
      mutationAccount.id,
      { marketId },
      sessionToken,
    );
    setPredictionMarketWatchlistState(response);
  }

  async function removePredictionMarketWatchlistItem(marketId: string) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return;
    const response = await stakesApi.removePredictionMarketWatchlistItem(
      mutationAccount.id,
      marketId,
      sessionToken,
    );
    setPredictionMarketWatchlistState(response);
  }

  async function updatePredictionMarketWatchlistItem(
    marketId: string,
    body: UpdatePredictionMarketWatchlistItemRequest,
  ) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return;
    const response = await stakesApi.updatePredictionMarketWatchlistItem(
      mutationAccount.id,
      marketId,
      body,
      sessionToken,
    );
    setPredictionMarketWatchlistState(response);
  }

  async function refreshStrategyState(accountId: string) {
    const strategyRows = await stakesApi.strategies(accountId, sessionToken);
    const policyRows = await Promise.all(
      strategyRows.map((strategy) =>
        stakesApi
          .strategyPolicy(accountId, strategy.strategyId, sessionToken)
          .catch(() => null),
      ),
    );
    if (loadedAccountRef.current?.id !== accountId) return;
    setStrategies(strategyRows as Strategy[]);
    setStrategyPolicies(
      policyRows.filter((policy): policy is StrategyPolicy => policy !== null),
    );
  }

  async function createBacktest(input: CreateBacktestRequest) {
    const account = getActiveAccountForMutation();
    if (!account)
      throw new Error("Select an account before running a backtest.");
    const sessionGeneration = authSessionGenerationRef.current;
    const progressScope = `${sessionGeneration}:${account.id}`;
    const result = await stakesApi.createBacktest(
      account.id,
      input,
      sessionToken,
    );
    backtestsRequestCache.invalidate(progressScope);
    if (
      isCurrentAuthSessionGeneration(
        sessionGeneration,
        authSessionGenerationRef.current,
      ) &&
      loadedAccountRef.current?.id === account.id
    ) {
      backtestMutationRef.current += 1;
      const backtest = backtestFromApi(result);
      setAccountBacktestsState((current) => [
        backtest,
        ...current.filter((item) => item.id !== backtest.id),
      ]);
      setSelectedBacktestId(backtest.id);
    }
    return result;
  }

  function strategyMutationError(error: unknown, fallback: string) {
    if (error instanceof Error && error.message === "STRATEGY_ALREADY_EXISTS") {
      return "This strategy already exists. Edit the existing strategy instead.";
    }
    return error instanceof Error ? error.message : fallback;
  }

  async function createSingleStockStrategy(input: SingleStockBuilderInput) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return false;
    try {
      await stakesApi.createStrategy(
        mutationAccount.id,
        {
          name: input.name,
          symbol: input.symbol.trim().toUpperCase(),
          aiGenerated: false,
          cashBufferPct: input.cashBufferPct,
          maxStockAllocationPct: input.maxStockAllocationPct,
          entryMovingAverageDays: input.entryMovingAverageDays,
          exitMovingAverageDays: input.exitMovingAverageDays,
          rebalanceDriftThresholdPct: input.rebalanceDriftThresholdPct,
          thesis: input.thesis,
          cadence: input.cadence,
          reviewDate: input.reviewDate,
          targetUnit: input.targetUnit,
          targetRangeMin: input.targetRangeMin,
          targetRangeMax: input.targetRangeMax,
          sentimentTriggers: input.sentimentTriggers,
          conditionTriggers: input.conditionTriggers,
          exitPlan: input.exitPlan,
        },
        sessionToken,
      );
      try {
        await refreshStrategyState(mutationAccount.id);
      } catch {
        setDataError(
          "Draft saved, but the strategy list could not be refreshed.",
        );
      }
      return true;
    } catch (error) {
      setDataError(strategyMutationError(error, "Unable to create strategy."));
      return false;
    }
  }

  async function createTwoStockStrategy(input: TwoStockBuilderInput) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return false;
    try {
      await stakesApi.createStrategy(
        mutationAccount.id,
        {
          name: input.name,
          symbols: [
            input.primarySymbol.trim().toUpperCase(),
            input.secondarySymbol.trim().toUpperCase(),
          ],
          aiGenerated: false,
          cashBufferPct: input.cashBufferPct,
          targetStockAllocationsPct: [
            input.primaryStockAllocationPct,
            input.secondaryStockAllocationPct,
          ],
          targetCashAllocationPct: input.targetCashAllocationPct,
          relativeStrengthLookbackDays: input.relativeStrengthLookbackDays,
          cashDefenseMovingAverageDays: input.cashDefenseMovingAverageDays,
          rebalanceDriftThresholdPct: input.rebalanceDriftThresholdPct,
          thesis: input.thesis,
          cadence: input.cadence,
          reviewDate: input.reviewDate,
          targetUnit: input.targetUnit,
          targetRangeMin: input.targetRangeMin,
          targetRangeMax: input.targetRangeMax,
          sentimentTriggers: input.sentimentTriggers,
          conditionTriggers: input.conditionTriggers,
          exitPlan: input.exitPlan,
        },
        sessionToken,
      );
      try {
        await refreshStrategyState(mutationAccount.id);
      } catch {
        setDataError(
          "Draft saved, but the strategy list could not be refreshed.",
        );
      }
      return true;
    } catch (error) {
      setDataError(strategyMutationError(error, "Unable to create strategy."));
      return false;
    }
  }

  async function updateStrategyLifecycle(
    strategyId: string,
    lifecycle: StrategyLifecycleStatus,
  ) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return false;
    try {
      const updated = await stakesApi.updateStrategyLifecycle(
        mutationAccount.id,
        strategyId,
        {
          lifecycle,
          reason: `Lifecycle changed to ${lifecycle} from the strategy registry.`,
          evidence: [],
        },
        sessionToken,
      );
      setStrategyPolicies((current) =>
        current.map((policy) =>
          policy.strategyId === updated.strategyId ? updated : policy,
        ),
      );
      setStrategies((current) =>
        current.map((strategy) =>
          strategy.strategyId === updated.strategyId
            ? { ...strategy, lifecycle: updated.lifecycle }
            : strategy,
        ),
      );
      return true;
    } catch (error) {
      setDataError(
        error instanceof Error ? error.message : "Unable to update lifecycle.",
      );
      return false;
    }
  }

  async function updateStrategyPolicy(
    strategyId: string,
    request: StrategyPolicyRevisionRequest,
  ) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return false;
    try {
      await stakesApi.updateStrategyPolicy(
        mutationAccount.id,
        strategyId,
        request,
        sessionToken,
      );
      await refreshStrategyState(mutationAccount.id);
      return true;
    } catch (error) {
      setDataError(
        error instanceof Error ? error.message : "Unable to update strategy.",
      );
      return false;
    }
  }

  async function updateStrategyDraft(
    strategyId: string,
    accountId: string,
    request: UpdateStrategyDraftRequest,
  ) {
    const account = getActiveAccountForMutation();
    if (!account || account.id !== accountId) {
      throw new Error(
        "The active account changed. Reopen the draft before saving.",
      );
    }
    await stakesApi.updateStrategyDraft(
      accountId,
      strategyId,
      request,
      sessionToken,
    );
    try {
      await refreshStrategyState(accountId);
    } catch {
      setDataError(
        "Draft saved, but the strategy list could not be refreshed.",
      );
    }
  }

  async function updateSupportedStrategySymbols(symbols: string[]) {
    const mutationAccount = getActiveAccountForMutation();
    if (!mutationAccount) return;
    setDataError("");
    try {
      const updated = await stakesApi.updateSupportedStrategySymbols(
        mutationAccount.id,
        { symbols },
        sessionToken,
      );
      setAccountSupportedStrategySymbolsState(updated);
      setAccountSettingsState((currentSettings) =>
        currentSettings
          ? {
              ...currentSettings,
              supportedStrategySymbols: updated.symbols,
            }
          : currentSettings,
      );
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Unable to update supported strategy symbols.",
      );
      throw error;
    }
  }

  async function connectAlpacaBrokerCredential(
    input: AlpacaBrokerCredentialInput,
  ): Promise<BrokerCredential> {
    const mutationAccount = await resolveActiveAccountForOnboarding();
    try {
      const credential = await stakesApi.connectAlpacaBrokerCredential(
        mutationAccount.id,
        {
          environment: input.environment,
          nickname: input.nickname,
          apiKey: input.apiKey,
          apiSecret: input.apiSecret,
          isDefault: input.isDefault,
        },
        sessionToken,
      );
      setAccountBrokerCredentialsState((currentCredentials) => [
        credential,
        ...currentCredentials.filter(
          (currentCredential) => currentCredential.id !== credential.id,
        ),
      ]);
      return credential;
    } catch (error) {
      setDataError(safeAccountOnboardingError(error));
      throw error;
    }
  }

  async function startSchwabOAuth(
    input: SchwabOAuthStartInput,
  ): Promise<SchwabOAuthStartResponse> {
    const mutationAccount = await resolveActiveAccountForOnboarding();
    try {
      return await stakesApi.startSchwabOAuth(
        mutationAccount.id,
        {
          environment: "live",
          appKey: input.appKey,
          redirectUri: input.redirectUri,
        },
        sessionToken,
      );
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Unable to start Schwab OAuth.",
      );
      throw error;
    }
  }

  async function discoverSchwabOAuthAccounts(
    input: SchwabOAuthDiscoveryInput,
  ): Promise<SchwabOAuthAccountDiscoveryResponse> {
    const mutationAccount = await resolveActiveAccountForOnboarding();
    try {
      return await stakesApi.discoverSchwabOAuthAccounts(
        mutationAccount.id,
        {
          environment: "live",
          appKey: input.appKey,
          appSecret: input.appSecret,
          code: input.code,
          redirectUri: input.redirectUri,
          state: input.state,
        },
        sessionToken,
      );
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Unable to discover Schwab accounts.",
      );
      throw error;
    }
  }

  async function connectDiscoveredSchwabAccounts(
    input: SchwabOAuthConnectDiscoveredInput,
  ) {
    const mutationAccount = await resolveActiveAccountForOnboarding();
    try {
      const credentials = await stakesApi.connectDiscoveredSchwabOAuthAccounts(
        mutationAccount.id,
        {
          environment: "live",
          nickname: input.nickname,
          oauthExchangeToken: input.oauthExchangeToken,
          accounts: input.accounts,
          defaultAccountHash: input.defaultAccountHash ?? null,
        },
        sessionToken,
      );
      const credentialIds = new Set(
        credentials.map((credential) => credential.id),
      );
      setAccountBrokerCredentialsState((currentCredentials) => [
        ...credentials,
        ...currentCredentials.filter(
          (currentCredential) => !credentialIds.has(currentCredential.id),
        ),
      ]);
      // OAuth discovery already proved these routes; pull balances right away
      // so the accounts show up in portfolio totals.
      void Promise.allSettled(credentials.map(syncStoredBrokerCredential)).then(
        () => loadAccountResources(mutationAccount.id, sessionToken),
      );
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Unable to connect Schwab accounts.",
      );
      throw error;
    }
  }

  async function discoverRobinhoodCryptoAccounts(
    input: RobinhoodCryptoDiscoveryInput,
  ): Promise<RobinhoodCryptoAccountDiscoveryResponse> {
    const mutationAccount = await resolveActiveAccountForOnboarding();
    try {
      return await stakesApi.discoverRobinhoodCryptoAccounts(
        mutationAccount.id,
        {
          environment: "live",
          apiKey: input.apiKey,
          base64PrivateKey: input.base64PrivateKey,
        },
        sessionToken,
      );
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Unable to discover Robinhood accounts.",
      );
      throw error;
    }
  }

  async function connectDiscoveredRobinhoodAccounts(
    input: RobinhoodCryptoConnectDiscoveredInput,
  ) {
    const mutationAccount = await resolveActiveAccountForOnboarding();
    try {
      const credentials = await stakesApi.connectRobinhoodBrokerCredentials(
        mutationAccount.id,
        {
          environment: "live",
          nickname: input.nickname,
          apiKey: input.apiKey,
          base64PrivateKey: input.base64PrivateKey,
          accounts: input.accounts,
          defaultAccountNumber: input.defaultAccountNumber ?? null,
          apiVersion: "v2",
        },
        sessionToken,
      );
      const credentialIds = new Set(
        credentials.map((credential) => credential.id),
      );
      setAccountBrokerCredentialsState((currentCredentials) => [
        ...credentials,
        ...currentCredentials.filter(
          (currentCredential) => !credentialIds.has(currentCredential.id),
        ),
      ]);
      void Promise.allSettled(
        credentials.map(validateStoredBrokerCredential),
      ).then(() => loadAccountResources(mutationAccount.id, sessionToken));
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Unable to connect Robinhood accounts.",
      );
      throw error;
    }
  }

  async function connectRobinhoodBrokerCredential(
    input: RobinhoodBrokerCredentialInput,
  ) {
    const mutationAccount = await resolveActiveAccountForOnboarding();
    try {
      const credential = await stakesApi.connectRobinhoodBrokerCredential(
        mutationAccount.id,
        {
          environment: "live",
          nickname: input.nickname,
          apiKey: input.apiKey,
          base64PrivateKey: input.base64PrivateKey,
          accountNumber: input.accountNumber,
          apiVersion: "v2",
          isDefault: input.isDefault,
        },
        sessionToken,
      );
      setAccountBrokerCredentialsState((currentCredentials) => [
        credential,
        ...currentCredentials.filter(
          (currentCredential) => currentCredential.id !== credential.id,
        ),
      ]);
      void validateStoredBrokerCredential(credential)
        .catch(() => null)
        .then(() => loadAccountResources(mutationAccount.id, sessionToken));
    } catch (error) {
      setDataError(
        error instanceof Error
          ? error.message
          : "Unable to connect Robinhood credentials.",
      );
      throw error;
    }
  }

  async function validateStoredBrokerCredential(credential: BrokerCredential) {
    const mutationAccount = getActiveAccountForBrokerMutation(credential);
    if (!mutationAccount) {
      throw new Error("No active account selected.");
    }
    const requestId = ++brokerCredentialRequestRef.current;
    brokerCredentialLatestValidationRequestRef.current[credential.id] =
      requestId;
    setBrokerCredentialValidationStates((currentStates) => ({
      ...currentStates,
      [credential.id]: pendingRequestState(requestId),
    }));
    try {
      const validation = await portfolioService.validateBrokerCredential(
        mutationAccount.id,
        credential.id,
        sessionToken,
      );
      if (
        brokerCredentialLatestValidationRequestRef.current[credential.id] !==
        requestId
      ) {
        return null;
      }
      setAccountBrokerCredentialsState((currentCredentials) =>
        currentCredentials.map((currentCredential) =>
          currentCredential.id === credential.id
            ? applyBrokerCredentialValidation(currentCredential, validation)
            : currentCredential,
        ),
      );
      setBrokerCredentialValidationStates((currentStates) => ({
        ...currentStates,
        [credential.id]: {
          status: "success",
          data: validation,
          completedAt: new Date().toISOString(),
        },
      }));
      return validation;
    } catch (error) {
      const message = accountOnboardingValidationFailure(error).message ?? "";
      if (
        brokerCredentialLatestValidationRequestRef.current[credential.id] !==
        requestId
      ) {
        return null;
      }
      setBrokerCredentialValidationStates((currentStates) => ({
        ...currentStates,
        [credential.id]: {
          status: "error",
          error: message,
          completedAt: new Date().toISOString(),
        },
      }));
      setDataError(message);
      throw error;
    }
  }

  async function syncStoredBrokerCredential(credential: BrokerCredential) {
    const mutationAccount = getActiveAccountForBrokerMutation(credential);
    if (!mutationAccount) {
      throw new Error("No active account selected.");
    }
    const requestId = ++brokerCredentialRequestRef.current;
    brokerCredentialLatestSyncRequestRef.current[credential.id] = requestId;
    setBrokerCredentialSyncStates((currentStates) => ({
      ...currentStates,
      [credential.id]: pendingRequestState(requestId),
    }));
    try {
      const snapshot = await portfolioService.syncBrokerCredential(
        mutationAccount.id,
        credential.id,
        sessionToken,
      );
      const syncedAt = snapshot.asOf ?? new Date().toISOString();
      if (
        brokerCredentialLatestSyncRequestRef.current[credential.id] !==
        requestId
      ) {
        return null;
      }
      setAccountBrokerCredentialsState((currentCredentials) =>
        currentCredentials.map((currentCredential) =>
          currentCredential.id === credential.id
            ? { ...currentCredential, lastUsedAt: syncedAt }
            : currentCredential,
        ),
      );
      setAccountPortfolioSnapshotsState((currentSnapshots) => [
        snapshot,
        ...currentSnapshots.filter(
          (currentSnapshot) => currentSnapshot.id !== snapshot.id,
        ),
      ]);
      setAccountPortfolioSnapshotHistoryState((currentHistory) => [
        snapshot,
        ...currentHistory.filter(
          (currentSnapshot) => currentSnapshot.id !== snapshot.id,
        ),
      ]);
      setBrokerCredentialSyncStates((currentStates) => ({
        ...currentStates,
        [credential.id]: {
          status: "success",
          data: snapshot,
          completedAt: new Date().toISOString(),
        },
      }));
      // The first sync creates the connected account that portfolio totals
      // are summed from, so reload it rather than only adding the snapshot.
      void loadAccountResources(mutationAccount.id, sessionToken);
      return snapshot;
    } catch (error) {
      const message = safeBrokerSyncError(error);
      if (
        brokerCredentialLatestSyncRequestRef.current[credential.id] !==
        requestId
      ) {
        return null;
      }
      setBrokerCredentialSyncStates((currentStates) => ({
        ...currentStates,
        [credential.id]: {
          status: "error",
          error: message,
          completedAt: new Date().toISOString(),
        },
      }));
      setDataError(message);
      throw error;
    }
  }

  async function updateStoredBrokerCredential(
    credential: BrokerCredential,
    body: UpdateBrokerCredentialRequest,
  ) {
    const mutationAccount = getActiveAccountForBrokerMutation(credential);
    if (!mutationAccount) {
      throw new Error("No active account selected.");
    }
    try {
      const updated = await portfolioService.updateBrokerCredential(
        mutationAccount.id,
        credential.id,
        body,
        sessionToken,
      );
      try {
        setAccountBrokerCredentialsState(
          await portfolioService.refreshBrokerCredentials(
            mutationAccount.id,
            sessionToken,
          ),
        );
      } catch {
        setAccountBrokerCredentialsState((currentCredentials) =>
          reconcileBrokerCredentialUpdate(
            currentCredentials,
            credential,
            updated,
          ),
        );
        setDataError(
          "Route updated, but the saved-route list could not be refreshed.",
        );
      }
      return updated;
    } catch (error) {
      setDataError(safeAccountOnboardingError(error));
      throw error;
    }
  }

  async function removeStoredBrokerCredential(credential: BrokerCredential) {
    const mutationAccount = getActiveAccountForBrokerMutation(credential);
    if (!mutationAccount) {
      throw new Error("No active account selected.");
    }
    try {
      const revoked = await portfolioService.removeBrokerCredential(
        mutationAccount.id,
        credential.id,
        sessionToken,
      );
      try {
        setAccountBrokerCredentialsState(
          await portfolioService.refreshBrokerCredentials(
            mutationAccount.id,
            sessionToken,
          ),
        );
      } catch {
        setAccountBrokerCredentialsState((currentCredentials) =>
          reconcileBrokerCredentialRemoval(
            currentCredentials,
            revoked,
            credential.isDefault,
          ),
        );
        setDataError(
          "Route removed, but the saved-route list could not be refreshed.",
        );
      }
      return revoked;
    } catch (error) {
      setDataError(safeAccountOnboardingError(error));
      throw error;
    }
  }

  return (
    <div className="app-shell">
      <div className="app-header">
        <header className="topbar">
          <div className="topbar-brand">
            <button
              aria-controls="workspace-navigation"
              aria-expanded={isWorkspaceMenuOpen}
              aria-label={
                isWorkspaceMenuOpen
                  ? "Close workspace menu"
                  : "Open workspace menu"
              }
              className="workspace-menu-trigger"
              onClick={() => setIsWorkspaceMenuOpen((isOpen) => !isOpen)}
              ref={workspaceMenuButtonRef}
              type="button"
            >
              <svg
                aria-hidden="true"
                fill="none"
                height="20"
                viewBox="0 0 20 20"
                width="20"
              >
                <path
                  d="M3 5.5h14M3 10h14M3 14.5h14"
                  stroke="currentColor"
                  strokeLinecap="round"
                  strokeWidth="1.7"
                />
              </svg>
            </button>
            <div className="brand-block">
              <div className="brand">Stakes</div>
              <div className="brand-subtitle">Internal strategy operations</div>
            </div>
          </div>
          <div className="topbar-controls">
            <div className="segmented-control" aria-label="Profile type">
              <button
                className={profileType === "admin" ? "is-active" : ""}
                disabled={profile.profileType !== "admin"}
                onClick={() => changeProfile("admin")}
                type="button"
              >
                Admin
              </button>
              <button
                className={profileType === "regular_user" ? "is-active" : ""}
                disabled={profile.profileType !== "regular_user"}
                onClick={() => changeProfile("regular_user")}
                type="button"
              >
                Regular
              </button>
            </div>
            <label className="account-select">
              <span>Platform Account</span>
              <select
                disabled={
                  profileType === "regular_user" || isAccountDataLoading
                }
                onChange={(event) =>
                  void changeActiveAccount(event.target.value)
                }
                value={activeAccountId ?? ""}
              >
                {platformAccountRows
                  .filter((account) =>
                    profile.accessiblePlatformAccountIds.includes(account.id),
                  )
                  .map((account) => (
                    <option key={account.id} value={account.id}>
                      {account.name}
                    </option>
                  ))}
              </select>
            </label>
            <div
              aria-label="Kill switch status"
              className="topbar-kill-switch"
              role="group"
            >
              <span>Kill switch</span>
              <StatusChip
                label={contextKillSwitch}
                tone={contextKillSwitchTone}
              />
            </div>
            <details className="profile-menu">
              <summary aria-label="Profile menu">
                <span className="profile-avatar" aria-hidden="true">
                  {profileInitial}
                </span>
                <span className="profile-menu-copy">
                  <span>{profileDisplayName}</span>
                  <span>{profileType === "admin" ? "Admin" : "Regular"}</span>
                </span>
              </summary>
              <div className="profile-menu-panel">
                <button
                  className={
                    activeScreenId === profileScreenId ? "is-active" : ""
                  }
                  onClick={(event) => {
                    handleNavigate(profileScreenId);
                    event.currentTarget
                      .closest("details")
                      ?.removeAttribute("open");
                  }}
                  type="button"
                >
                  <span>Profile</span>
                  <span>Access</span>
                </button>
                <button onClick={() => void handleSignOut()} type="button">
                  <span>Sign out</span>
                  <span>Access</span>
                </button>
              </div>
            </details>
          </div>
        </header>

        <aside
          aria-label="Workspace navigation"
          aria-modal={isWorkspaceMenuOpen ? true : undefined}
          className={`sidebar${isWorkspaceMenuOpen ? " is-open" : ""}`}
          id="workspace-navigation"
          ref={workspaceDrawerRef}
          role={isWorkspaceMenuOpen ? "dialog" : "complementary"}
        >
          <div className="sidebar-header">
            <button
              aria-label="Close workspace menu"
              className="sidebar-close"
              onClick={() => setIsWorkspaceMenuOpen(false)}
              ref={workspaceDrawerCloseRef}
              type="button"
            >
              <svg
                aria-hidden="true"
                fill="none"
                height="20"
                viewBox="0 0 20 20"
                width="20"
              >
                <path
                  d="m5 5 10 10M15 5 5 15"
                  stroke="currentColor"
                  strokeLinecap="round"
                  strokeWidth="1.7"
                />
              </svg>
            </button>
          </div>
          <div
            aria-label="Profile type"
            className="mobile-profile-control"
            role="group"
          >
            <div className="eyebrow">Profile type</div>
            <div className="segmented-control">
              <button
                className={profileType === "admin" ? "is-active" : ""}
                disabled={profile.profileType !== "admin"}
                onClick={() => changeProfile("admin")}
                type="button"
              >
                Admin
              </button>
              <button
                className={profileType === "regular_user" ? "is-active" : ""}
                disabled={profile.profileType !== "regular_user"}
                onClick={() => changeProfile("regular_user")}
                type="button"
              >
                Regular
              </button>
            </div>
          </div>
          <nav className="nav-list" aria-label="Workspace sections">
            {groupedNavigationScreens.map((navigationGroup) => {
              const journey = navigationJourney[navigationGroup.group];
              const activeNavigationScreen =
                navigationGroup.screens.find(
                  (screen) => screen.id === activeScreenId,
                ) ?? navigationGroup.primaryScreen;
              const isExpanded =
                expandedNavigationGroup === navigationGroup.group;

              return (
                <section
                  className={[
                    "nav-group",
                    navigationGroup.isActive ? "is-active" : "",
                    isExpanded ? "is-expanded" : "",
                  ]
                    .filter(Boolean)
                    .join(" ")}
                  key={navigationGroup.group}
                >
                  <button
                    aria-current={
                      navigationGroup.isActive ? "location" : undefined
                    }
                    aria-controls={
                      isExpanded ? "workspace-navigation-submenu" : undefined
                    }
                    aria-expanded={isExpanded}
                    className="nav-group-summary"
                    onClick={() =>
                      setExpandedNavigationGroup(
                        isExpanded ? null : navigationGroup.group,
                      )
                    }
                    type="button"
                  >
                    <span className="nav-group-step">{journey.step}</span>
                    <span className="nav-group-copy">
                      <span className="nav-primary-kicker">
                        {journey.phase}
                      </span>
                      <span className="nav-primary-label">
                        {navigationGroup.group}
                      </span>
                      {navigationGroup.isActive && (
                        <span className="nav-group-current">
                          {activeNavigationScreen.label}
                        </span>
                      )}
                    </span>
                    <span
                      aria-hidden="true"
                      className="nav-group-count"
                    >
                      {navigationGroup.screens.length}
                    </span>
                  </button>
                  {isExpanded && (
                    <div
                      aria-label={`${navigationGroup.group} screens`}
                      className="nav-submenu-panel"
                      id="workspace-navigation-submenu"
                      role="group"
                    >
                      <div className="nav-submenu-heading">
                        <strong>{navigationGroup.group}</strong>
                        <span>
                          {navigationGroup.screens.length}{" "}
                          {navigationGroup.screens.length === 1
                            ? "screen"
                            : "screens"}
                        </span>
                      </div>
                      <div className="nav-submenu">
                        {navigationGroup.screens.map((screen) => (
                          <button
                            aria-current={
                              screen.id === activeScreenId ? "page" : undefined
                            }
                            className={
                              screen.id === activeScreenId
                                ? "nav-item is-active"
                                : "nav-item"
                            }
                            key={screen.id}
                            onClick={() => handleNavigate(screen.id)}
                            type="button"
                          >
                            <span>{screen.label}</span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </section>
              );
            })}
          </nav>
        </aside>
        {isWorkspaceMenuOpen && (
          <button
            aria-label="Close workspace menu"
            className="workspace-nav-backdrop"
            onClick={() => setIsWorkspaceMenuOpen(false)}
            type="button"
          />
        )}
      </div>

      <div className="workspace">
        <main className="main">
          <WorkflowReadinessPanel
            isLoading={isWorkflowReadinessLoading}
            items={readinessItems}
            onNavigate={handleNavigate}
          />

          <section className="screen-layout">
            <div className="screen-content">
              <div className="screen-header">
                <div className="screen-title-copy">
                  <div className="eyebrow">
                    {activeJourney
                      ? `${activeJourney.step} / ${activeJourney.phase}`
                      : activeTemplate?.group}
                  </div>
                  <h2>{activeTemplate?.label}</h2>
                  {activeJourney && <p>{activeJourney.description}</p>}
                </div>
                {nextNavigationScreen && (
                  <button
                    className="journey-next-button"
                    onClick={() => handleNavigate(nextNavigationScreen.id)}
                    type="button"
                  >
                    <span>Next</span>
                    <strong>{nextNavigationScreen.label}</strong>
                  </button>
                )}
              </div>

              {dataError && (
                <div className="login-error" style={{ marginBottom: 16 }}>
                  {dataError}
                </div>
              )}

              {activeScreenId === "admin-profile" && (
                <AdminProfileScreen
                  account={activeAccount}
                  profile={profile}
                  userProfiles={
                    accountUsers.length > 0 ? accountUsers : [profile]
                  }
                />
              )}
              {activeScreenId === "regular-profile" && (
                <RegularProfileScreen
                  account={activeAccount}
                  profile={profile}
                />
              )}
              {activeScreenId === "account-dashboard" &&
                (activeAccountId &&
                (isPortfolioDataLoading ||
                  (isAccountDataLoading && !accountForPortfolio)) ? (
                  <AccountDashboardLoadingState />
                ) : (
                  <PortfolioManagementScreen
                    account={accountForPortfolio}
                    canManageBrokerCredentials={canManageBrokerCredentialLifecycle(
                      profile.profileType,
                    )}
                    backtest={latestBacktest}
                    brokerCredentials={accountBrokerCredentials}
                    brokerIntegrationSetups={brokerIntegrationSetups}
                    connectedAccounts={accountConnectedAccounts}
                    deployments={accountDeployments}
                    alerts={accountAlerts}
                    jobs={accountJobs}
                    performanceAttribution={accountPerformanceAttribution}
                    snapshots={accountPortfolioSnapshots}
                    strategies={accountStrategies}
                    onConnectAlpaca={connectAlpacaBrokerCredential}
                    onConnectDiscoveredSchwab={connectDiscoveredSchwabAccounts}
                    onConnectDiscoveredRobinhood={
                      connectDiscoveredRobinhoodAccounts
                    }
                    onConnectRobinhood={connectRobinhoodBrokerCredential}
                    onDiscoverRobinhoodCrypto={discoverRobinhoodCryptoAccounts}
                    onDiscoverSchwabOAuth={discoverSchwabOAuthAccounts}
                    onStartSchwabOAuth={startSchwabOAuth}
                    onValidateBrokerCredential={validateStoredBrokerCredential}
                    onSyncBrokerCredential={syncStoredBrokerCredential}
                    onUpdateBrokerCredential={updateStoredBrokerCredential}
                    onRemoveBrokerCredential={removeStoredBrokerCredential}
                    onNavigate={handleNavigate}
                    brokerCredentialValidationStates={
                      brokerCredentialValidationStates
                    }
                    brokerCredentialSyncStates={brokerCredentialSyncStates}
                  />
                ))}
              {activeScreenId === "connected-accounts" && (
                <ConnectedAccountsScreen
                  accounts={accountConnectedAccounts}
                  brokerCredentials={accountBrokerCredentials}
                  brokerIntegrationSetups={brokerIntegrationSetups}
                  canManageBrokerCredentials={canManageBrokerCredentialLifecycle(
                    profile.profileType,
                  )}
                  onConnectAlpaca={connectAlpacaBrokerCredential}
                  onConnectDiscoveredSchwab={connectDiscoveredSchwabAccounts}
                  onConnectDiscoveredRobinhood={
                    connectDiscoveredRobinhoodAccounts
                  }
                  onConnectRobinhood={connectRobinhoodBrokerCredential}
                  onDiscoverRobinhoodCrypto={discoverRobinhoodCryptoAccounts}
                  onDiscoverSchwabOAuth={discoverSchwabOAuthAccounts}
                  onStartSchwabOAuth={startSchwabOAuth}
                  onValidateBrokerCredential={validateStoredBrokerCredential}
                  onSyncBrokerCredential={syncStoredBrokerCredential}
                  onUpdateBrokerCredential={updateStoredBrokerCredential}
                  onRemoveBrokerCredential={removeStoredBrokerCredential}
                  brokerCredentialValidationStates={
                    brokerCredentialValidationStates
                  }
                  brokerCredentialSyncStates={brokerCredentialSyncStates}
                />
              )}
              {activeScreenId === "research-management" && (
                <ResearchManagementScreen
                  account={activeAccount}
                  backtests={accountBacktests}
                  connectedAccount={paperTradingConnectedAccount}
                  isPollingProgress={isPollingProgress}
                  jobs={accountJobs}
                  onCreateSingleStockStrategy={createSingleStockStrategy}
                  onCreateTwoStockStrategy={createTwoStockStrategy}
                  onNavigate={handleNavigate}
                  profile={profile}
                  progressLastUpdatedAt={progressLastUpdatedAt}
                  progressPollError={progressPollError}
                  strategies={accountStrategies}
                  token={sessionToken}
                />
              )}
              {activeScreenId === "prediction-markets" && (
                <PredictionMarketsScreen
                  account={activeAccount}
                  complianceGate={predictionMarketComplianceGateState}
                  credentialReadiness={predictionMarketCredentialReadinessState}
                  detailResponse={predictionMarketDetailState}
                  integrationSetups={predictionMarketIntegrationSetups}
                  onAddToWatchlist={addPredictionMarketWatchlistItem}
                  onCreateRealOrderPreviewGate={
                    createPredictionMarketRealOrderPreviewGate
                  }
                  onCreateRealOrderSubmitGate={
                    createPredictionMarketRealOrderSubmitGate
                  }
                  onCreateRealOrderCancelGate={
                    createPredictionMarketRealOrderCancelGate
                  }
                  onCreateRealOrderReconciliationGate={
                    createPredictionMarketRealOrderReconciliationGate
                  }
                  onCreatePositionSyncGate={
                    createPredictionMarketPositionSyncGate
                  }
                  onCreateResolutionSyncGate={
                    createPredictionMarketResolutionSyncGate
                  }
                  onCreateSimulatedOrderPreview={
                    createPredictionMarketSimulatedOrderPreview
                  }
                  onCreateRiskEvaluation={createPredictionMarketRiskEvaluation}
                  onCreateMetadataSyncGate={
                    createPredictionMarketMetadataSyncGate
                  }
                  onCreateOrderbookSyncGate={
                    createPredictionMarketOrderbookSyncGate
                  }
                  onLoadDetail={loadPredictionMarketDetail}
                  onLoadOrderbook={loadPredictionMarketOrderbook}
                  onRemoveFromWatchlist={removePredictionMarketWatchlistItem}
                  onSaveWatchlistResearch={updatePredictionMarketWatchlistItem}
                  onSearch={searchPredictionMarkets}
                  operationsReadiness={predictionMarketOperationsReadinessState}
                  orderbookResponse={predictionMarketOrderbookState}
                  positionsResponse={predictionMarketPositionsState}
                  realOrdersResponse={predictionMarketRealOrdersState}
                  redemptionGate={predictionMarketRedemptionGateState}
                  riskPolicy={predictionMarketRiskPolicyState}
                  searchResponse={predictionMarketSearchState}
                  simulationResponse={predictionMarketSimulationState}
                  strategyIdeasResponse={predictionMarketStrategyIdeasState}
                  watchlistResponse={predictionMarketWatchlistState}
                />
              )}
              {activeScreenId === "strategy-registry" && (
                <StrategyRegistryScreen
                  connectedAccount={paperTradingConnectedAccount}
                  onCreateSingleStockStrategy={createSingleStockStrategy}
                  onCreateTwoStockStrategy={createTwoStockStrategy}
                  onNavigate={handleNavigate}
                  onUpdateStrategyPolicy={updateStrategyPolicy}
                  onUpdateStrategyDraft={updateStrategyDraft}
                  onUpdateStrategyLifecycle={updateStrategyLifecycle}
                  policies={accountStrategyPolicies}
                  strategies={accountStrategies}
                />
              )}
              {activeScreenId === "backtest-lab" && (
                <BacktestLabScreen
                  key={activeAccountId ?? "no-account"}
                  accountId={activeAccountId ?? undefined}
                  backtests={accountBacktests}
                  isPollingProgress={isPollingProgress}
                  jobs={accountJobs}
                  onNavigate={handleNavigate}
                  onCreateBacktest={createBacktest}
                  onSelectBacktest={setSelectedBacktestId}
                  progressLastUpdatedAt={progressLastUpdatedAt}
                  progressPollError={progressPollError}
                  strategies={accountStrategies}
                  token={sessionToken}
                />
              )}
              {activeScreenId === "leaderboard" && (
                <LeaderboardScreen
                  backtests={accountBacktests}
                  onNavigate={handleNavigate}
                  strategies={accountStrategies}
                />
              )}
              {activeScreenId === "daily-scan" && (
                <DailyScanFeature
                  accountId={activeAccountState?.id ?? ""}
                  token={sessionToken}
                />
              )}
              {activeScreenId === "plan-detail" && (
                <PlanDetailFeature
                  accountId={activeAccountState?.id ?? ""}
                  token={sessionToken}
                />
              )}
              {activeScreenId === "holdings-review" && (
                <HoldingsReviewFeature
                  accountId={activeAccountState?.id ?? ""}
                  token={sessionToken}
                />
              )}
              {activeScreenId === "execution-management" && (
                <ExecutionManagementScreen
                  connectedAccount={paperTradingConnectedAccount}
                  deployments={accountDeployments}
                  executionControls={accountExecutionControlsState}
                  onCancelPaperOrder={handleCancelPaperOrder}
                  onPaperOrderRecoveryAction={handlePaperOrderRecoveryAction}
                  onEmergencyStop={handleEmergencyStop}
                  onManualPaperOrder={handleManualPaperOrder}
                  onReplacePaperOrder={handleReplacePaperOrder}
                  onNavigate={handleNavigate}
                  profile={profile}
                  strategy={accountStrategies[0]}
                />
              )}
              {activeScreenId === "paper-deployments" && (
                <PaperDeploymentsScreen
                  automationCycles={accountAutomationCyclesState}
                  hasMoreAutomationCycles={accountAutomationCyclesHasMore}
                  deployments={accountDeployments}
                  isLoadingMoreAutomationCycles={isLoadingMoreAutomationCycles}
                  onLoadMoreAutomationCycles={loadOlderAutomationCycles}
                  onNavigate={handleNavigate}
                />
              )}
              {activeScreenId === "operations-management" && (
                <OperationsManagementScreen
                  account={activeAccount}
                  auditEvents={accountAuditEvents}
                  connectedAccounts={accountConnectedAccounts}
                  pilotEnrollments={accountPilotEnrollments}
                  pilotEnrollmentError={accountPilotEnrollmentError}
                  jobs={accountJobs}
                  providerRequests={accountProviderRequests}
                  retentionPolicy={accountRetentionPolicyState}
                  riskChecks={accountRiskChecks}
                  riskPolicy={accountRiskPolicyState}
                  onNavigate={handleNavigate}
                  onReleaseGateSignoff={handleReleaseGateSignoff}
                  onUpdateSupportedStrategySymbols={
                    updateSupportedStrategySymbols
                  }
                  releaseGates={accountReleaseGateState}
                  settings={accountSettingsState}
                  supportedStrategySymbols={
                    accountSupportedStrategySymbolsState
                  }
                />
              )}
              {activeScreenId === "audit-health" && (
                <AuditHealthScreen
                  account={activeAccount}
                  auditEvents={accountAuditEvents}
                  jobs={accountJobs}
                />
              )}
              {activeScreenId === "portfolio-snapshots" && (
                <PortfolioSnapshotsFeature
                  connectedAccounts={accountConnectedAccounts}
                  snapshots={accountPortfolioSnapshots}
                  snapshotHistory={accountPortfolioSnapshotHistory}
                />
              )}
              {activeScreenId === "strategy-builder" && (
                <StrategyBuilderScreen
                  connectedAccount={paperTradingConnectedAccount}
                  onCreateSingleStockStrategy={createSingleStockStrategy}
                  onCreateTwoStockStrategy={createTwoStockStrategy}
                />
              )}
              {activeScreenId === "strategy-detail" && (
                <StrategyDetailScreen
                  strategy={accountStrategies[0]}
                  connectedAccount={paperTradingConnectedAccount}
                  onNavigate={handleNavigate}
                />
              )}
              {activeScreenId === "decision-workspace" && (
                <DecisionWorkspaceScreen
                  strategies={accountStrategies}
                  connectedAccount={paperTradingConnectedAccount}
                />
              )}
              {activeScreenId === "decision-detail" && (
                <DecisionDetailScreen
                  strategy={accountStrategies[0]}
                  connectedAccount={paperTradingConnectedAccount}
                  onNavigate={handleNavigate}
                  strategies={accountStrategies}
                  token={sessionToken}
                />
              )}
              {activeScreenId === "trade-call-dashboard" && (
                <TradeCallDashboardScreen tradeCalls={accountTradeCalls} />
              )}
              {activeScreenId === "confidence-center" && (
                <ConfidenceCenterScreen
                  backtests={accountBacktests}
                  strategy={accountStrategies[0]}
                  token={sessionToken}
                />
              )}
              {activeScreenId === "backtest-detail" && (
                <BacktestDetailScreen
                  backtest={
                    accountBacktests.find(
                      (item) => item.id === selectedBacktestId,
                    ) ?? accountBacktests[0]
                  }
                  onNavigate={handleNavigate}
                  token={sessionToken}
                />
              )}
              {activeScreenId === "order-preview" && (
                <OrderPreviewScreen
                  strategy={accountStrategies[0]}
                  connectedAccount={paperTradingConnectedAccount}
                  onNavigate={handleNavigate}
                />
              )}
              {activeScreenId === "order-approval" && (
                <OrderApprovalScreen
                  strategy={accountStrategies[0]}
                  profile={profile}
                />
              )}
              {activeScreenId === "paper-orders" && (
                <PaperOrdersScreen
                  deployments={accountDeployments}
                  onNavigate={handleNavigate}
                />
              )}
              {activeScreenId === "paper-order-detail" && (
                <PaperOrderDetailScreen
                  accountId={activeAccountId ?? ""}
                  deployment={accountDeployments[0]}
                  token={sessionToken}
                />
              )}
              {activeScreenId === "risk-guardrails" && (
                <RiskGuardrailsScreen
                  account={activeAccount}
                  riskChecks={accountRiskChecks}
                  riskPolicy={accountRiskPolicyState}
                />
              )}
              {activeScreenId === "provider-requests" && (
                <ProviderRequestsScreen
                  connectedAccounts={accountConnectedAccounts}
                  providerRequests={accountProviderRequests}
                />
              )}
              {activeScreenId === "settings-retention" && (
                <SettingsRetentionScreen
                  account={activeAccount}
                  retentionPolicy={accountRetentionPolicyState}
                  settings={accountSettingsState}
                />
              )}
            </div>
          </section>
        </main>
      </div>
    </div>
  );
}

function Metric({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function EmptyState({ label }: { label: string }) {
  return <div className="empty-state">{label}</div>;
}

function AccountDashboardLoadingState() {
  return (
    <div
      aria-label="Loading portfolio management data"
      className="account-dashboard-loading"
      role="status"
    >
      <div className="account-dashboard-loading-heading">
        <span className="loading-placeholder loading-placeholder-label" />
        <span className="loading-placeholder loading-placeholder-title" />
        <span className="loading-placeholder loading-placeholder-copy" />
      </div>
      <div className="account-dashboard-loading-metrics">
        {Array.from({ length: 4 }, (_, index) => (
          <span
            className="loading-placeholder loading-placeholder-metric"
            key={index}
          />
        ))}
      </div>
      <div className="account-dashboard-loading-panels">
        <span className="loading-placeholder loading-placeholder-panel" />
        <span className="loading-placeholder loading-placeholder-panel" />
      </div>
      <span className="sr-only">Loading account data.</span>
    </div>
  );
}

function getReadinessTone(status: WorkflowReadinessItem["status"]) {
  if (status === "complete") {
    return "good";
  }
  if (status === "error") {
    return "danger";
  }
  if (status === "blocked") {
    return "warn";
  }
  return "neutral";
}

function getReadinessSummaryTone(
  items: ReadonlyArray<{ status: WorkflowReadinessItem["status"] }>,
): "good" | "warn" | "danger" {
  if (items.some((item) => item.status === "error")) {
    return "danger";
  }
  if (items.some((item) => item.status === "blocked")) {
    return "warn";
  }
  return "good";
}

function getReadinessSummaryLabel(
  items: ReadonlyArray<{ status: WorkflowReadinessItem["status"] }>,
) {
  const errorCount = items.filter((item) => item.status === "error").length;
  const blockerCount = items.filter((item) => item.status === "blocked").length;
  const parts = [
    ...(errorCount > 0
      ? [`${errorCount} error${errorCount === 1 ? "" : "s"}`]
      : []),
    ...(blockerCount > 0
      ? [`${blockerCount} blocker${blockerCount === 1 ? "" : "s"}`]
      : []),
  ];
  return parts.length > 0 ? parts.join(" · ") : "0 blockers";
}

type CompactReadinessCardItem = {
  id: string;
  label: string;
  description: string;
  status: WorkflowReadinessItem["status"];
  statusLabel: string;
  targetScreen?: ScreenId;
  actionLabel?: string;
};

function CompactReadinessGrid({
  className,
  items,
  onNavigate,
}: {
  className?: string;
  items: CompactReadinessCardItem[];
  onNavigate?: (screen: ScreenId) => void;
}) {
  return (
    <div className={`compact-readiness-grid ${className ?? ""}`.trim()}>
      {items.map((item) => {
        const actionLabel = item.actionLabel;
        const targetScreen = item.targetScreen;

        return (
          <details
            className={`compact-readiness-card ${item.status}`}
            key={item.id}
          >
            <summary>
              <span className="compact-readiness-title">
                <strong>{item.label}</strong>
              </span>
              <StatusChip
                label={item.statusLabel}
                tone={getReadinessTone(item.status)}
              />
            </summary>
            <p>{item.description}</p>
            {onNavigate && targetScreen && actionLabel && (
              <button onClick={() => onNavigate(targetScreen)} type="button">
                {actionLabel}
              </button>
            )}
          </details>
        );
      })}
    </div>
  );
}

function WorkflowReadinessPanel({
  isLoading,
  items,
  onNavigate,
}: {
  isLoading: boolean;
  items: WorkflowReadinessItem[];
  onNavigate: (screen: ScreenId) => void;
}) {
  const { completedCount, blockedCount, errorCount } =
    getWorkflowReadinessSummary(items, isLoading);
  const blockerLabel = getReadinessSummaryLabel(items);

  return (
    <section
      aria-busy={isLoading}
      aria-label="Workflow readiness"
      className="readiness-panel"
    >
      <div className="readiness-panel-header">
        <div>
          <div className="eyebrow">Workflow Readiness</div>
          <h3>Execution path</h3>
        </div>
        <div className="status-stack">
          {isLoading ? (
            <StatusChip label="Loading account state" tone="neutral" />
          ) : (
            <>
              <StatusChip
                label={`${completedCount}/${items.length} ready`}
                tone={completedCount === items.length ? "good" : "neutral"}
              />
              <StatusChip
                label={blockerLabel}
                tone={
                  errorCount > 0
                    ? "danger"
                    : blockedCount > 0
                      ? "warn"
                      : "good"
                }
              />
            </>
          )}
        </div>
      </div>
      <WorkflowReadinessStepper
        isLoading={isLoading}
        items={items}
        onNavigate={onNavigate}
      />
    </section>
  );
}

type TradingMode = "paper" | "live";

type TradingModeGroup = {
  mode: TradingMode;
  accounts: ConnectedAccount[];
  equity: number;
  cash: number;
  invested: number;
};

const getTradingMode = (kind: ConnectedFinancialAccountKind): TradingMode =>
  kind === "paper" ? "paper" : "live";

const tradingModeOrder: Record<TradingMode, number> = { paper: 0, live: 1 };

const sortAccountsByTradingMode = <
  T extends { kind: ConnectedFinancialAccountKind },
>(
  accounts: T[],
) =>
  [...accounts].sort(
    (left, right) =>
      tradingModeOrder[getTradingMode(left.kind)] -
      tradingModeOrder[getTradingMode(right.kind)],
  );

// Paper balances are simulated and live balances are real money, so they are
// summarized separately and never added together.
function groupAccountsByTradingMode(
  accounts: ConnectedAccount[],
): TradingModeGroup[] {
  return (["paper", "live"] as const)
    .map((mode) => {
      const modeAccounts = accounts.filter(
        (account) => getTradingMode(account.kind) === mode,
      );
      return {
        mode,
        accounts: modeAccounts,
        equity: modeAccounts.reduce(
          (total, account) => total + account.equity,
          0,
        ),
        cash: modeAccounts.reduce((total, account) => total + account.cash, 0),
        invested: modeAccounts.reduce(
          (total, account) => total + getStockMarketValue(account),
          0,
        ),
      };
    })
    .filter((group) => group.accounts.length > 0);
}

function AccountModeBadge({
  mode,
  readOnly = false,
}: {
  mode: TradingMode;
  readOnly?: boolean;
}) {
  const label =
    mode === "paper" ? "Paper" : readOnly ? "Live · read-only" : "Live";
  return (
    <span
      className={`mode-badge mode-badge-${mode}`}
      title={
        mode === "paper"
          ? "Paper trading: simulated funds, no real money"
          : "Live account: real money"
      }
    >
      <span aria-hidden="true" className="mode-badge-dot" />
      {label}
    </span>
  );
}

function ConnectedAccountModeBadge({ account }: { account: ConnectedAccount }) {
  return (
    <AccountModeBadge
      mode={getTradingMode(account.kind)}
      readOnly={account.kind === "live_read_only"}
    />
  );
}

function TradingModePanel({ group }: { group: TradingModeGroup }) {
  const titleId = `portfolio-mode-${group.mode}-title`;
  const allReadOnly = group.accounts.every(
    (account) => account.kind === "live_read_only",
  );
  const stockAllocation = getAllocationPct(group.invested, group.equity);
  const cashAllocation = getAllocationPct(group.cash, group.equity);
  const note =
    group.mode === "paper"
      ? "Simulated funds. Strategies, backtests, and paper orders run against this balance."
      : allReadOnly
        ? "Real money, synced read-only. Stakes does not place orders in these accounts."
        : "Real money. Orders in these accounts change real positions.";

  return (
    <section
      aria-labelledby={titleId}
      className={`portfolio-mode-panel portfolio-mode-${group.mode}`}
    >
      <div className="portfolio-mode-header">
        <h3 id={titleId}>
          {group.mode === "paper" ? "Paper trading" : "Live accounts"}
        </h3>
        <AccountModeBadge
          mode={group.mode}
          readOnly={group.mode === "live" && allReadOnly}
        />
      </div>
      <div className="portfolio-mode-value">
        <span>{group.mode === "paper" ? "Paper equity" : "Live equity"}</span>
        <strong>{formatCurrency(group.equity)}</strong>
        <span>
          {formatCurrency(group.invested)} invested /{" "}
          {formatCurrency(group.cash)} cash · {group.accounts.length}{" "}
          {group.accounts.length === 1 ? "account" : "accounts"}
        </span>
      </div>
      <div
        className="allocation-meter"
        aria-label={`${group.mode} allocation mix`}
      >
        <div
          className="allocation-meter-bar"
          style={{
            gridTemplateColumns: `${Math.max(stockAllocation, 0.01)}fr ${Math.max(
              cashAllocation,
              0.01,
            )}fr`,
          }}
        >
          <span className="allocation-stock" />
          <span className="allocation-cash" />
        </div>
        <div className="allocation-meter-legend">
          <span>Stock {formatPercent(stockAllocation)}</span>
          <span>Cash {formatPercent(cashAllocation)}</span>
        </div>
      </div>
      <p className="portfolio-mode-note">{note}</p>
    </section>
  );
}

function PortfolioModeSummary({ accounts }: { accounts: ConnectedAccount[] }) {
  const groups = groupAccountsByTradingMode(accounts);

  if (groups.length === 0) {
    return (
      <section
        className="portfolio-mode-empty"
        aria-label="Balances by account type"
      >
        <strong>No accounts connected yet</strong>
        <span>
          Add an Alpaca paper route to start paper trading. Live broker accounts
          appear in a separate section once synced.
        </span>
      </section>
    );
  }

  return (
    <section
      className="portfolio-mode-summary"
      aria-label="Balances by account type"
    >
      {groups.length > 1 && (
        <p className="portfolio-mode-caption">
          Paper and live balances are shown separately and never combined.
        </p>
      )}
      <div className="portfolio-mode-grid">
        {groups.map((group) => (
          <TradingModePanel group={group} key={group.mode} />
        ))}
      </div>
    </section>
  );
}

function HoldingAllocationList({ holdings }: { holdings: PortfolioHolding[] }) {
  const topHoldings = getTopHoldings(holdings);

  if (topHoldings.length === 0) {
    return <EmptyState label="No holdings available." />;
  }

  return (
    <div className="holding-list">
      {topHoldings.map((holding, index) => (
        <div className="holding-row" key={`${holding.symbol}-${index}`}>
          <div>
            <strong>{holding.symbol}</strong>
            <span>{formatCurrency(holding.marketValue)}</span>
          </div>
          <div className="holding-row-meter">
            <span
              style={{ width: `${Math.min(holding.allocationPct, 100)}%` }}
            />
          </div>
          <span>{formatPercent(holding.allocationPct)}</span>
        </div>
      ))}
    </div>
  );
}

function AdminProfileScreen({
  account,
  profile,
  userProfiles,
}: {
  account?: PlatformAccountView;
  profile: UserProfile;
  userProfiles: UserProfile[];
}) {
  if (!account) {
    return <EmptyState label="No platform account selected." />;
  }

  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="Admin" value={profile.displayName} />
        <Metric
          label="Managed accounts"
          value={String(profile.accessiblePlatformAccountIds.length)}
        />
        <Metric label="Last login" value={formatDate(profile.lastLoginAt)} />
      </div>
      <div className="two-column">
        <section className="surface">
          <h3>Account Profile</h3>
          <dl className="definition-list">
            <div>
              <dt>Platform account ID</dt>
              <dd>{account.id}</dd>
            </div>
            <div>
              <dt>Status</dt>
              <dd>{account.status}</dd>
            </div>
            <div>
              <dt>Default currency</dt>
              <dd>{account.defaultCurrency}</dd>
            </div>
            <div>
              <dt>Created</dt>
              <dd>{formatDate(account.createdAt)}</dd>
            </div>
          </dl>
        </section>
        <section className="surface">
          <h3>Account Settings</h3>
          <dl className="definition-list">
            <div>
              <dt>Allowed asset classes</dt>
              <dd>{account.allowedAssetClasses.join(", ")}</dd>
            </div>
            <div>
              <dt>Feature flags</dt>
              <dd>{account.featureFlags.join(", ")}</dd>
            </div>
            <div>
              <dt>Risk limits</dt>
              <dd>
                {account.riskLimits.maxStrategyAllocation} allocation,{" "}
                {account.riskLimits.maxSinglePosition} position,{" "}
                {account.riskLimits.minCashBuffer} cash
              </dd>
            </div>
          </dl>
        </section>
      </div>
      <section className="surface">
        <h3>Users In Selected Account</h3>
        <div className="table">
          <div className="table-row table-head">
            <span>Name</span>
            <span>Email</span>
            <span>Profile</span>
            <span>Status</span>
          </div>
          {userProfiles
            .filter((user) =>
              user.accessiblePlatformAccountIds.includes(account.id),
            )
            .map((user) => (
              <div className="table-row" key={user.userId}>
                <span>{user.displayName}</span>
                <span>{user.email}</span>
                <span>{user.profileType}</span>
                <span>
                  <StatusChip label={user.status} />
                </span>
              </div>
            ))}
        </div>
      </section>
    </div>
  );
}

function RegularProfileScreen({
  account,
  profile,
}: {
  account?: PlatformAccountView;
  profile: UserProfile;
}) {
  if (!account) {
    return <EmptyState label="No assigned platform account." />;
  }

  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="User" value={profile.displayName} />
        <Metric label="Profile" value={profile.profileType} />
        <Metric label="Assigned account" value={account.name} />
      </div>
      <section className="surface">
        <h3>Personal Profile</h3>
        <dl className="definition-list">
          <div>
            <dt>User ID</dt>
            <dd>{profile.userId}</dd>
          </div>
          <div>
            <dt>Email</dt>
            <dd>{profile.email}</dd>
          </div>
          <div>
            <dt>Status</dt>
            <dd>{profile.status}</dd>
          </div>
          <div>
            <dt>Last login</dt>
            <dd>{formatDate(profile.lastLoginAt)}</dd>
          </div>
        </dl>
      </section>
      <section className="surface">
        <h3>Allowed Actions</h3>
        <div className="data-list wide">
          {profile.allowedActions.map((action) => (
            <span key={action}>{action}</span>
          ))}
          {profile.restrictedActions.map((action) => (
            <span key={action}>{action}</span>
          ))}
        </div>
      </section>
    </div>
  );
}

type TradeDeskOrderRow = {
  id: string;
  symbol: string;
  side: "buy" | "sell";
  status: PortfolioOrder["status"];
  notional: string;
  filledQuantity: string;
  averageFillPrice: string;
  submittedAt: string;
  environment: "paper" | "live_read_only" | "manual";
  source: string;
  dataStatus: PortfolioOrder["dataStatus"];
};

function getTradeDeskOrderTone(
  status: TradeDeskOrderRow["status"],
): "neutral" | "good" | "warn" | "danger" {
  if (status === "filled") {
    return "good";
  }
  if (status === "rejected") {
    return "danger";
  }
  if (status === "cancelled") {
    return "warn";
  }
  return "neutral";
}

type AttributionCells = [
  ReactNode,
  ReactNode,
  ReactNode,
  ReactNode,
  ReactNode,
  ReactNode,
  ReactNode,
  ReactNode,
  ReactNode,
  ...ReactNode[],
];

type AttributionDisplayRow = {
  id: string;
  label: string;
  netPnl: string;
  cells: AttributionCells;
};

function PortfolioTableCell({
  label,
  children,
  valueClassName,
}: {
  label: string;
  children: ReactNode;
  valueClassName?: string;
}) {
  return (
    <div className="portfolio-table-cell">
      <small className="portfolio-table-cell-label">{label}</small>
      <div className={valueClassName}>{children}</div>
    </div>
  );
}

function TechnicalCodeDetails({
  label,
  codes,
}: {
  label: string;
  codes: string[];
}) {
  if (codes.length === 0) return null;

  return (
    <details className="technical-details">
      <summary>
        {label} ({codes.length})
      </summary>
      <ul>
        {codes.map((code, index) => (
          <li key={`${code}-${index}`}>
            <span>{formatTradeCallLabel(code)}</span>
            <code>{code}</code>
          </li>
        ))}
      </ul>
    </details>
  );
}

function AttributionIdentity({ label, id }: { label: string; id: string }) {
  if (label === id) return <span>{id}</span>;

  return (
    <details className="attribution-identity">
      <summary>{label}</summary>
      <code>{id}</code>
    </details>
  );
}

function AttributionIdentifiers({
  ids,
  label,
  names,
}: {
  ids: string[];
  label: string;
  names?: Map<string, string>;
}) {
  if (ids.length === 0) return <span>—</span>;
  if (ids.length === 1 && names) {
    return (
      <AttributionIdentity id={ids[0]} label={names.get(ids[0]) ?? ids[0]} />
    );
  }

  return (
    <details className="attribution-identifiers">
      <summary>
        {ids.length} {label}
        {ids.length === 1 ? "" : "s"}
      </summary>
      <ul>
        {ids.map((id, index) => (
          <li key={`${id}-${index}`}>
            {names?.get(id) && <span>{names.get(id)}</span>}
            <code>{id}</code>
          </li>
        ))}
      </ul>
    </details>
  );
}

function AttributionTable({
  title,
  columns,
  rows,
}: {
  title: string;
  columns: string[];
  rows: AttributionDisplayRow[];
}) {
  const tableRowStyle = {
    gridTemplateColumns: `minmax(150px, 1.25fr) repeat(${columns.length - 1}, minmax(95px, 1fr))`,
    minWidth: `${Math.max(760, 150 + (columns.length - 1) * 105)}px`,
  };

  return (
    <section className="attribution-breakdown">
      <h5>{title}</h5>
      {rows.length === 0 ? (
        <p className="attribution-empty">No records available.</p>
      ) : (
        <>
          <div
            className="table attribution-table"
            role="table"
            aria-label={title}
          >
            <div
              className="table-row table-head"
              role="row"
              style={tableRowStyle}
            >
              {columns.map((column) => (
                <span key={column} role="columnheader">
                  {column}
                </span>
              ))}
            </div>
            {rows.map((row) => (
              <div
                className="table-row"
                key={row.id}
                role="row"
                style={tableRowStyle}
              >
                {row.cells.map((cell, index) => (
                  <div key={columns[index]} role="cell">
                    {cell}
                  </div>
                ))}
              </div>
            ))}
          </div>
          <div className="attribution-compact-list">
            {rows.map((row) => (
              <details className="attribution-compact-row" key={row.id}>
                <summary>
                  <strong>{row.label}</strong>
                  <span>Net P&amp;L: {row.netPnl}</span>
                </summary>
                <dl>
                  {columns.map((column, index) => (
                    <div key={column}>
                      <dt>{column}</dt>
                      <dd>{row.cells[index]}</dd>
                    </div>
                  ))}
                </dl>
              </details>
            ))}
          </div>
        </>
      )}
    </section>
  );
}

type EvidenceSummaryTone = "verified" | "neutral" | "warning";

const getEvidenceStatusPresentation = (
  status: string,
): { label: string; tone: EvidenceSummaryTone } => {
  switch (status.toLowerCase()) {
    case "complete":
    case "recorded":
    case "verified":
      return {
        label: status.toLowerCase() === "recorded" ? "Recorded" : "Complete",
        tone: "verified",
      };
    case "not_recorded":
    case "not recorded":
      return { label: "Not recorded", tone: "neutral" };
    case "not_applicable":
    case "not applicable":
      return { label: "Not applicable", tone: "neutral" };
    case "unavailable":
      return { label: "Unavailable", tone: "warning" };
    case "partial":
      return { label: "Partial", tone: "warning" };
    default:
      return { label: formatTradeCallLabel(status), tone: "neutral" };
  }
};

const formatEvidenceLimitation = (code: string) => {
  const suffixLabels = [
    ["_NOT_APPLICABLE", "Not applicable"],
    ["_NOT_RECORDED", "Not recorded"],
    ["_UNAVAILABLE", "Unavailable"],
  ] as const;
  const matchingSuffix = suffixLabels.find(([suffix]) => code.endsWith(suffix));

  if (!matchingSuffix) return formatTradeCallLabel(code);

  const [suffix, status] = matchingSuffix;
  const subject = formatTradeCallLabel(code.slice(0, -suffix.length));
  return `${subject}: ${status}`;
};

function EvidenceAuditSummary({
  attribution,
  getAccountName,
}: {
  attribution: PerformanceAttribution;
  getAccountName: (accountId: string) => string;
}) {
  const providerStatus = getEvidenceStatusPresentation(
    attribution.transactionEvidenceStatus,
  );
  const auditStatus = getEvidenceStatusPresentation(
    attribution.auditCoverage.eventCount > 0 ? "recorded" : "not_recorded",
  );
  const strategyStatusValue =
    attribution.strategyAttributions.length === 0
      ? "unavailable"
      : attribution.strategyAttributions.every(
            (row) => row.attributionStatus === "complete",
          )
        ? "complete"
        : "partial";
  const strategyStatus = getEvidenceStatusPresentation(strategyStatusValue);
  const auditCounts = attribution.auditCoverage;
  const limitations = Array.from(
    new Set([
      ...attribution.transactionEvidenceLimitations,
      ...attribution.limitations,
    ]),
  );

  return (
    <section
      className="evidence-audit-summary"
      aria-labelledby="evidence-audit-summary-title"
    >
      <div className="evidence-audit-summary-heading">
        <div>
          <h5 id="evidence-audit-summary-title">
            Evidence &amp; audit summary
          </h5>
          <p>
            Evidence availability and audit activity for this attribution
            period.
          </p>
        </div>
        <span>
          Generated{" "}
          <time dateTime={attribution.generatedAt}>
            {formatTimestamp(attribution.generatedAt)}
          </time>
        </span>
      </div>

      <div className="evidence-audit-summary-grid">
        <article
          className="evidence-audit-item"
          data-tone={providerStatus.tone}
        >
          <div className="evidence-audit-item-heading">
            <h6>Provider evidence</h6>
            <span className="evidence-audit-status">
              <span aria-hidden="true" />
              {providerStatus.label}
            </span>
          </div>
          <p>
            {attribution.transactionEvidenceStatus === "complete"
              ? "Provider transaction evidence is available for the selected period."
              : attribution.transactionEvidenceStatus === "partial"
                ? "Some provider transaction evidence is missing or incomplete."
                : "Provider transaction evidence was not provided."}
          </p>
        </article>

        <article className="evidence-audit-item" data-tone={auditStatus.tone}>
          <div className="evidence-audit-item-heading">
            <h6>Audit activity</h6>
            <span className="evidence-audit-status">
              <span aria-hidden="true" />
              {auditCounts.eventCount > 0
                ? `${auditCounts.eventCount} event${auditCounts.eventCount === 1 ? "" : "s"} recorded`
                : "No events recorded"}
            </span>
          </div>
          <p className="evidence-audit-counts">
            Recommendations {auditCounts.recommendationCount} · Approvals{" "}
            {auditCounts.approvalCount} · Fills {auditCounts.fillCount} · Risk
            decisions {auditCounts.riskDecisionCount} · Operator actions{" "}
            {auditCounts.operatorActionCount}
          </p>
        </article>

        <article
          className="evidence-audit-item"
          data-tone={strategyStatus.tone}
        >
          <div className="evidence-audit-item-heading">
            <h6>Strategy attribution</h6>
            <span className="evidence-audit-status">
              <span aria-hidden="true" />
              {strategyStatus.label}
            </span>
          </div>
          <p>
            {strategyStatusValue === "unavailable"
              ? "No strategy attribution data was provided."
              : strategyStatusValue === "complete"
                ? "Strategy results are linked to the available account evidence."
                : "Some strategy results could not be linked to complete evidence."}
          </p>
        </article>
      </div>

      <details className="evidence-audit-details">
        <summary>View audit details</summary>
        <div className="evidence-audit-detail-grid">
          <section>
            <h6>Evidence sources</h6>
            {attribution.sourceData.length === 0 ? (
              <p>No evidence sources were provided.</p>
            ) : (
              <ul className="evidence-audit-source-list">
                {attribution.sourceData.map((source) => (
                  <li key={`${source.sourceType}-${source.sourceId}`}>
                    <div>
                      <strong>{formatTradeCallLabel(source.sourceType)}</strong>
                      <span>
                        {source.connectedFinancialAccountId
                          ? getAccountName(source.connectedFinancialAccountId)
                          : "Account not applicable"}
                        {" · "}
                        {getEvidenceStatusPresentation(source.dataStatus).label}
                      </span>
                    </div>
                    <time dateTime={source.recordedAt}>
                      {formatTimestamp(source.recordedAt)}
                    </time>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section>
            <h6>Audit events</h6>
            {attribution.auditEvents.length === 0 ? (
              <p>No audit events recorded.</p>
            ) : (
              <ul className="evidence-audit-source-list">
                {attribution.auditEvents.map((event) => (
                  <li key={event.auditEventId}>
                    <div>
                      <strong>{formatTradeCallLabel(event.action)}</strong>
                      <span>
                        {formatTradeCallLabel(event.actorType)} ·{" "}
                        {formatTradeCallLabel(event.outcome)}
                      </span>
                    </div>
                    <time dateTime={event.occurredAt}>
                      {formatTimestamp(event.occurredAt)}
                    </time>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>

        {limitations.length > 0 && (
          <section className="evidence-audit-limitations">
            <h6>Availability notes</h6>
            <ul>
              {limitations.map((limitation) => (
                <li key={limitation}>{formatEvidenceLimitation(limitation)}</li>
              ))}
            </ul>
          </section>
        )}
      </details>
    </section>
  );
}

function UnifiedStockTradeDesk({
  account,
  connectedAccounts,
  deployments,
  performanceAttribution,
  snapshots,
  strategies,
}: {
  account: PlatformAccountView;
  connectedAccounts: ConnectedAccount[];
  deployments: Deployment[];
  performanceAttribution: PerformanceAttribution | null;
  snapshots: PortfolioSnapshot[];
  strategies: Strategy[];
}) {
  const {
    currentSnapshots,
    incomplete: snapshotCoverageIncomplete,
    complete: snapshotCoverageComplete,
  } = getTradeDeskSnapshotCoverage(connectedAccounts, snapshots);
  const snapshotHoldings =
    currentSnapshots.length > 0
      ? currentSnapshots.flatMap((snapshot) => snapshot.holdings)
      : connectedAccounts.flatMap(getNormalizedHoldings);
  const latestSnapshot = [...currentSnapshots].sort(
    (left, right) =>
      new Date(right.asOf).getTime() - new Date(left.asOf).getTime(),
  )[0];
  const currentEquity = connectedAccounts.reduce(
    (total, connectedAccount) => total + connectedAccount.equity,
    0,
  );
  const currentCash = connectedAccounts.reduce(
    (total, connectedAccount) => total + connectedAccount.cash,
    0,
  );
  const currentBuyingPower = connectedAccounts.reduce(
    (total, connectedAccount) => total + connectedAccount.buyingPower,
    0,
  );
  const staleAccounts = connectedAccounts.filter(
    (connectedAccount) =>
      connectedAccount.freshness !== "fresh" ||
      connectedAccount.syncStatus !== "synced",
  );
  const staleHoldings = snapshotHoldings.filter(
    (holding) => holding.dataStatus !== "fresh",
  );
  const unreconciledSnapshots = currentSnapshots.filter(
    (snapshot) => snapshot.reconciliationStatus !== "reconciled",
  );
  const snapshotHealthWarnings = currentSnapshots.flatMap((snapshot) => [
    ...snapshot.warnings,
    ...snapshot.syncErrors,
    ...(snapshot.syncStatus === "succeeded"
      ? []
      : [`${snapshot.connectedFinancialAccountId}: ${snapshot.syncStatus}`]),
  ]);
  const currentAllocationBySymbol = getTradeDeskAllocationBySymbol(
    snapshotHoldings,
    currentEquity,
    snapshotCoverageComplete,
  );

  const connectedAccountNameById = new Map(
    connectedAccounts.map((connectedAccount) => [
      connectedAccount.id,
      connectedAccount.nickname,
    ]),
  );
  const getConnectedAccountName = (accountId: string) => {
    const knownName = connectedAccountNameById.get(accountId);
    if (knownName) return knownName;

    const accountIndex =
      performanceAttribution?.accountAttributions.findIndex(
        (row) =>
          row.connectedFinancialAccountId === accountId ||
          row.label === accountId,
      ) ?? -1;
    return accountIndex >= 0
      ? `Connected account ${accountIndex + 1}`
      : "Connected account";
  };
  const strategyNameById = new Map<string, string>();
  for (const strategy of strategies) {
    const existingName = strategyNameById.get(strategy.strategyId);
    strategyNameById.set(
      strategy.strategyId,
      existingName === undefined || existingName === strategy.name
        ? strategy.name
        : "",
    );
  }

  const allocationRows = strategies.flatMap((strategy) => {
    const allocations: Array<[string, number]> =
      strategy.strategyType === "single_stock_vs_cash"
        ? [
            [
              strategy.assetValidation.symbol,
              strategy.targetStockAllocationPct,
            ],
            ["CASH", strategy.targetCashAllocationPct],
          ]
        : [
            [
              strategy.universeSymbols[0],
              strategy.targetStockAllocationsPct[0],
            ],
            [
              strategy.universeSymbols[1],
              strategy.targetStockAllocationsPct[1],
            ],
            ["CASH", strategy.targetCashAllocationPct],
          ];
    return allocations.map(([symbol, targetAllocation]) => ({
      strategy: strategy.name,
      version: strategy.version,
      symbol,
      currentAllocation: snapshotCoverageIncomplete
        ? null
        : (currentAllocationBySymbol.get(symbol) ?? 0),
      targetAllocation,
      deployments: deployments.filter(
        (deployment) =>
          deployment.strategyVersionId === strategy.strategyVersionId,
      ),
    }));
  });

  const providerOrders: TradeDeskOrderRow[] = currentSnapshots.flatMap(
    (snapshot) =>
      snapshot.orders.map((order) => ({
        id: `${snapshot.id}-${order.providerOrderId}`,
        symbol: order.symbol,
        side: order.side,
        status: order.status,
        notional: formatCurrency(order.notional),
        filledQuantity: String(order.filled.filledQuantity),
        averageFillPrice: formatNullableCurrency(order.filled.averageFillPrice),
        submittedAt: order.submittedAt,
        environment: snapshot.providerEnvironment,
        source: getTradeDeskOrderSource(
          snapshot.provider,
          snapshot.connectedFinancialAccountId,
          connectedAccountNameById,
        ),
        dataStatus: order.dataStatus,
      })),
  );
  const paperOrders: TradeDeskOrderRow[] = deployments.flatMap((deployment) =>
    deployment.paperOrders.map((order) => ({
      id: order.paperOrderId,
      symbol: order.symbol,
      side: order.side,
      status: order.status,
      notional: order.notional,
      filledQuantity: order.filledQuantity,
      averageFillPrice: order.averageFillPrice,
      submittedAt: order.submittedAt,
      environment:
        deployment.environment === "paper" ? "paper" : "live_read_only",
      source: `Paper execution record · ${deployment.connectedAccountName}`,
      dataStatus: "fresh" as const,
    })),
  );
  const orderRows = [...providerOrders, ...paperOrders];
  const openOrders = orderRows.filter(
    (order) =>
      order.status === "accepted" || order.status === "partially_filled",
  );
  const filledOrders = orderRows.filter(
    (order) => Number(order.filledQuantity) > 0 || order.status === "filled",
  );
  const staleOrders = orderRows.filter((order) => order.dataStatus !== "fresh");
  const dataWarningCount = new Set([
    ...staleAccounts.map(
      (connectedAccount) => `account:${connectedAccount.id}`,
    ),
    ...staleHoldings.map((holding) => `holding:${holding.symbol}`),
    ...staleOrders.map((order) => `order:${order.id}`),
    ...unreconciledSnapshots.map((snapshot) => `reconciliation:${snapshot.id}`),
    ...snapshotHealthWarnings,
    ...(snapshotCoverageIncomplete ? ["SNAPSHOT_COVERAGE_INCOMPLETE"] : []),
  ]).size;

  const hasCompleteDayPerformance =
    snapshotCoverageComplete &&
    currentSnapshots.every(
      (snapshot) => snapshot.performance.dayChange !== null,
    );
  const dayPnl = hasCompleteDayPerformance
    ? currentSnapshots.reduce(
        (total, snapshot) => total + (snapshot.performance.dayChange ?? 0),
        0,
      )
    : null;
  const dayPnlPct =
    dayPnl !== null && currentEquity - dayPnl !== 0
      ? (dayPnl / (currentEquity - dayPnl)) * 100
      : null;
  const hasCompletePeriodPerformance =
    snapshotCoverageComplete &&
    currentSnapshots.every(
      (snapshot) => snapshot.performance.periodChange !== null,
    );
  const snapshotPeriodPnl = hasCompletePeriodPerformance
    ? currentSnapshots.reduce(
        (total, snapshot) => total + (snapshot.performance.periodChange ?? 0),
        0,
      )
    : null;
  const fixturePeriodPnl =
    currentSnapshots.length === 0
      ? connectedAccounts.reduce(
          (total, connectedAccount) => total + connectedAccount.pnl,
          0,
        )
      : 0;
  const periodPnl =
    snapshotPeriodPnl !== null
      ? snapshotPeriodPnl
      : fixturePeriodPnl !== 0
        ? fixturePeriodPnl
        : null;
  const periodPnlPct =
    periodPnl !== null && currentEquity - periodPnl !== 0
      ? (periodPnl / (currentEquity - periodPnl)) * 100
      : null;
  const dayPerformanceSource =
    dayPnl === null
      ? "Provider day baseline unavailable"
      : currentSnapshots.every(
            (snapshot) => snapshot.performance.daySource === "provider_account",
          )
        ? "Provider account"
        : "Performance source unavailable";
  const periodPerformanceSource =
    snapshotPeriodPnl !== null
      ? currentSnapshots.every(
          (snapshot) =>
            snapshot.performance.periodSource === "snapshot_history",
        )
        ? "Portfolio snapshot history"
        : "Performance source unavailable"
      : fixturePeriodPnl !== 0
        ? "Local demo account fixture"
        : "Snapshot history baseline unavailable";
  const dayPerformancePeriod =
    dayPnl === null
      ? "Previous close → latest sync"
      : (currentSnapshots.find((snapshot) => snapshot.performance.dayPeriod)
          ?.performance.dayPeriod ??
        "Previous provider close → current snapshot");
  const periodPerformancePeriod =
    periodPnl === null
      ? "Requires a prior snapshot"
      : periodPerformanceSource === "Local demo account fixture"
        ? "Seeded demo baseline"
        : currentSnapshots[0]?.performance.periodStart &&
            currentSnapshots[0].performance.periodEnd
          ? `${formatDate(currentSnapshots[0].performance.periodStart)} → ${formatDate(currentSnapshots[0].performance.periodEnd)}`
          : "Previous snapshot → latest snapshot";
  const latestSnapshotLabel = latestSnapshot
    ? `${latestSnapshot.provider} · ${getTradeDeskEnvironmentLabel(
        latestSnapshot.providerEnvironment,
      )} · ${formatDate(latestSnapshot.asOf)}`
    : "No portfolio snapshot loaded";

  return (
    <section
      className="surface trade-desk-panel"
      aria-label="Unified stock trade desk"
    >
      <div className="panel-heading trade-desk-heading">
        <div>
          <div className="eyebrow">Unified stock trade desk</div>
          <h3>{account.name}</h3>
          <p className="body-copy">
            Read-only account, portfolio, strategy, and order state for the
            selected stock lane.
          </p>
        </div>
        <div className="status-stack">
          <StatusChip
            label={
              connectedAccounts.some(
                (connectedAccount) => connectedAccount.kind === "paper",
              )
                ? "Paper route available"
                : "No paper route"
            }
            tone={
              connectedAccounts.some(
                (connectedAccount) => connectedAccount.kind === "paper",
              )
                ? "good"
                : "warn"
            }
          />
          <StatusChip
            label={
              dataWarningCount === 0
                ? "Data current"
                : `${dataWarningCount} data warning${dataWarningCount === 1 ? "" : "s"}`
            }
            tone={dataWarningCount === 0 ? "good" : "warn"}
          />
        </div>
      </div>

      <div className="summary-grid trade-desk-account-summary">
        <Metric label="Account status" value={account.status} />
        <Metric label="Currency" value={account.defaultCurrency} />
        <Metric
          label="Broker routes"
          value={String(connectedAccounts.length)}
        />
        <Metric label="Kill switch" value={account.killSwitch} />
      </div>

      <div className="trade-desk-grid">
        <section className="trade-desk-card trade-desk-portfolio-card">
          <div className="panel-heading">
            <div>
              <h4>Portfolio state</h4>
              <p className="body-copy">Latest account and holding snapshot.</p>
            </div>
            <StatusChip
              label={latestSnapshotLabel}
              tone={dataWarningCount === 0 ? "good" : "warn"}
            />
          </div>
          <div className="summary-grid trade-desk-metrics">
            <Metric
              label="Total equity"
              value={formatCurrency(currentEquity)}
            />
            <Metric label="Cash" value={formatCurrency(currentCash)} />
            <Metric
              label="Invested"
              value={formatCurrency(currentEquity - currentCash)}
            />
            <Metric
              label="Buying power"
              value={formatCurrency(currentBuyingPower)}
            />
          </div>
          <div className="trade-desk-performance-grid">
            <div className="trade-desk-performance-card">
              <span>Day performance</span>
              <strong>
                {dayPnl === null ? "Not available" : formatCurrency(dayPnl)}
              </strong>
              <small className="trade-desk-performance-meta">
                <span>Source: {dayPerformanceSource}</span>
                <span>
                  Period: {dayPerformancePeriod}
                  {dayPnlPct === null ? "" : ` · ${formatPercent(dayPnlPct)}`}
                </span>
              </small>
            </div>
            <div className="trade-desk-performance-card">
              <span>Period performance</span>
              <strong>
                {periodPnl === null
                  ? "Not available"
                  : formatCurrency(periodPnl)}
              </strong>
              <small className="trade-desk-performance-meta">
                <span>Source: {periodPerformanceSource}</span>
                <span>
                  Period: {periodPerformancePeriod}
                  {periodPnlPct === null
                    ? ""
                    : ` · ${formatPercent(periodPnlPct)}`}
                </span>
              </small>
            </div>
          </div>
        </section>

        <section className="trade-desk-card trade-desk-attribution-card">
          <div className="panel-heading">
            <div>
              <h4>Performance attribution</h4>
              <p className="body-copy">
                Trace portfolio results to account snapshots, positions, and
                paper execution records.
              </p>
            </div>
            <div className="status-stack">
              {performanceAttribution && (
                <StatusChip
                  label={`Attribution ${performanceAttribution.attributionStatus}`}
                  tone={
                    performanceAttribution.attributionStatus === "complete"
                      ? "good"
                      : "warn"
                  }
                />
              )}
              <StatusChip
                label={performanceAttribution?.freshnessStatus ?? "unavailable"}
                tone={
                  performanceAttribution?.freshnessStatus === "fresh"
                    ? "good"
                    : "warn"
                }
              />
            </div>
          </div>
          {!performanceAttribution ? (
            <EmptyState label="Performance attribution is not available." />
          ) : (
            <>
              <div className="summary-grid trade-desk-metrics">
                <Metric
                  label="Observed equity change"
                  value={formatNullableCurrency(
                    performanceAttribution.observedEquityChange,
                  )}
                />
                <Metric
                  label="Net P&L"
                  value={formatNullableCurrency(performanceAttribution.netPnl)}
                />
                <Metric
                  label="Unrealized P&L"
                  value={formatNullableCurrency(
                    performanceAttribution.unrealizedPnl,
                  )}
                />
                <Metric
                  label="Realized P&L"
                  value={formatNullableCurrency(
                    performanceAttribution.realizedPnl,
                  )}
                />
                <Metric
                  label="Cash flows"
                  value={formatNullableCurrency(
                    performanceAttribution.cashFlows,
                  )}
                />
                <Metric
                  label="Fees"
                  value={formatNullableCurrency(performanceAttribution.fees)}
                />
                <Metric
                  label="Other adjustments"
                  value={formatNullableCurrency(
                    performanceAttribution.otherAdjustments,
                  )}
                />
                <Metric
                  label="Audit events"
                  value={String(
                    performanceAttribution.auditCoverage.eventCount,
                  )}
                />
              </div>
              <AttributionTable
                title="Account attribution"
                columns={[
                  "Account",
                  "Observed change",
                  "Realized",
                  "Unrealized",
                  "Cash flows",
                  "Fees",
                  "Other adjustments",
                  "Net P&L",
                  "Activity",
                ]}
                rows={performanceAttribution.accountAttributions.map(
                  (row): AttributionDisplayRow => {
                    const accountId =
                      row.connectedFinancialAccountId ?? row.label;
                    const accountName = getConnectedAccountName(accountId);
                    return {
                      id: row.id,
                      label: accountName,
                      netPnl: formatNullableCurrency(row.netPnl),
                      cells: [
                        <AttributionIdentity
                          id={accountId}
                          label={accountName}
                        />,
                        formatNullableCurrency(row.observedEquityChange),
                        formatNullableCurrency(row.realizedPnl),
                        formatNullableCurrency(row.unrealizedPnl),
                        formatNullableCurrency(row.cashFlows),
                        formatNullableCurrency(row.fees),
                        formatNullableCurrency(row.otherAdjustments),
                        formatNullableCurrency(row.netPnl),
                        `${row.activityCount} · ${formatCurrency(row.activityNotional)}`,
                      ],
                    };
                  },
                )}
              />
              <AttributionTable
                title="Strategy attribution"
                columns={[
                  "Strategy",
                  "Accounts",
                  "Realized",
                  "Unrealized",
                  "Cash flows",
                  "Fees",
                  "Other adjustments",
                  "Net P&L",
                  "Orders",
                  "Notional",
                ]}
                rows={performanceAttribution.strategyAttributions.map(
                  (row): AttributionDisplayRow => {
                    const strategyName =
                      strategyNameById.get(row.label) || row.label;
                    return {
                      id: row.id,
                      label: strategyName,
                      netPnl: formatNullableCurrency(row.netPnl),
                      cells: [
                        <AttributionIdentity
                          id={row.label}
                          label={strategyName}
                        />,
                        <AttributionIdentifiers
                          ids={row.connectedFinancialAccountIds}
                          label="account"
                          names={connectedAccountNameById}
                        />,
                        formatNullableCurrency(row.realizedPnl),
                        formatNullableCurrency(row.unrealizedPnl),
                        formatNullableCurrency(row.cashFlows),
                        formatNullableCurrency(row.fees),
                        formatNullableCurrency(row.otherAdjustments),
                        formatNullableCurrency(row.netPnl),
                        String(row.activityCount),
                        formatCurrency(row.activityNotional),
                      ],
                    };
                  },
                )}
              />
              <AttributionTable
                title="Position attribution"
                columns={[
                  "Position",
                  "Account",
                  "Market value",
                  "Realized P&L",
                  "Unrealized P&L",
                  "Cash flows",
                  "Fees",
                  "Other adjustments",
                  "Net P&L",
                ]}
                rows={performanceAttribution.positionAttributions.map(
                  (row): AttributionDisplayRow => {
                    const accountId = row.connectedFinancialAccountId;
                    return {
                      id: row.id,
                      label: row.symbol ?? row.label,
                      netPnl: formatNullableCurrency(row.netPnl),
                      cells: [
                        row.symbol,
                        accountId ? (
                          <AttributionIdentity
                            id={accountId}
                            label={getConnectedAccountName(accountId)}
                          />
                        ) : null,
                        formatNullableCurrency(row.marketValue),
                        formatNullableCurrency(row.realizedPnl),
                        formatNullableCurrency(row.unrealizedPnl),
                        formatNullableCurrency(row.cashFlows),
                        formatNullableCurrency(row.fees),
                        formatNullableCurrency(row.otherAdjustments),
                        formatNullableCurrency(row.netPnl),
                      ],
                    };
                  },
                )}
              />
              <EvidenceAuditSummary
                attribution={performanceAttribution}
                getAccountName={getConnectedAccountName}
              />
            </>
          )}
        </section>

        <section className="trade-desk-card trade-desk-routes-card">
          <div className="panel-heading">
            <div>
              <h4>Account routes</h4>
              <p className="body-copy">
                Environment and sync state stay visible.
              </p>
            </div>
          </div>
          <div className="trade-desk-route-list">
            {connectedAccounts.length === 0 ? (
              <EmptyState label="No connected account routes." />
            ) : (
              connectedAccounts.map((connectedAccount) => (
                <div className="trade-desk-route" key={connectedAccount.id}>
                  <div>
                    <strong>{connectedAccount.nickname}</strong>
                    <span>
                      {connectedAccount.provider} ·{" "}
                      {getTradeDeskEnvironmentLabel(connectedAccount.kind)}
                    </span>
                    <span title={connectedAccount.id}>
                      Account ID: {connectedAccount.id}
                    </span>
                  </div>
                  <div className="status-stack">
                    <StatusChip
                      label={getTradeDeskEnvironmentLabel(
                        connectedAccount.kind,
                      )}
                      tone={connectedAccount.kind === "paper" ? "good" : "warn"}
                    />
                    <StatusChip
                      label={connectedAccount.freshness}
                      tone={
                        connectedAccount.freshness === "fresh" ? "good" : "warn"
                      }
                    />
                  </div>
                </div>
              ))
            )}
          </div>
          <p className="trade-desk-source">
            Portfolio source: {latestSnapshotLabel}. No live order action is
            available from this view.
          </p>
        </section>
      </div>

      <section className="trade-desk-card">
        <div className="panel-heading">
          <div>
            <h4>Strategy allocations</h4>
            <p className="body-copy">
              Current allocation comes from the latest portfolio snapshot.
              Target allocation comes from the immutable strategy version.
            </p>
          </div>
          <StatusChip
            label={`${strategies.length} version${strategies.length === 1 ? "" : "s"}`}
          />
        </div>
        {allocationRows.length === 0 ? (
          <EmptyState label="No strategy allocation targets are loaded." />
        ) : (
          <div className="table trade-desk-strategy-table responsive-portfolio-table">
            <div className="table-row table-head">
              <span>Strategy</span>
              <span>Symbol</span>
              <span>Current</span>
              <span>Target</span>
              <span>Environment</span>
            </div>
            {allocationRows.map((row) => (
              <div
                className="table-row"
                key={`${row.strategy}-${row.version}-${row.symbol}`}
              >
                <PortfolioTableCell label="Strategy">
                  {row.strategy} {row.version}
                </PortfolioTableCell>
                <PortfolioTableCell label="Symbol">
                  {row.symbol}
                </PortfolioTableCell>
                <PortfolioTableCell label="Current">
                  {row.currentAllocation === null
                    ? "Not available"
                    : formatPercent(row.currentAllocation)}
                </PortfolioTableCell>
                <PortfolioTableCell label="Target">
                  {formatPercent(row.targetAllocation)}
                </PortfolioTableCell>
                <PortfolioTableCell label="Environment">
                  <StatusChip
                    label={
                      row.deployments.length > 0
                        ? row.deployments
                            .map(
                              (deployment) =>
                                `${getTradeDeskEnvironmentLabel(deployment.environment)} · ${deployment.connectedAccountName}`,
                            )
                            .join(", ")
                        : "Not deployed"
                    }
                    tone={
                      row.deployments.some(
                        (deployment) => deployment.environment === "paper",
                      )
                        ? "good"
                        : row.deployments.length > 0
                          ? "warn"
                          : "neutral"
                    }
                  />
                </PortfolioTableCell>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="trade-desk-card">
        <div className="panel-heading">
          <div>
            <h4>Orders and fills</h4>
            <p className="body-copy">
              Provider orders and paper execution records are shown together
              with their source and environment.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={`${openOrders.length} open`}
              tone={openOrders.length ? "warn" : "good"}
            />
            <StatusChip
              label={`${filledOrders.length} with fills`}
              tone="neutral"
            />
          </div>
        </div>
        {orderRows.length === 0 ? (
          <EmptyState label="No open orders or fills are available." />
        ) : (
          <div className="table trade-desk-order-table responsive-portfolio-table">
            <div className="table-row table-head">
              <span>Source</span>
              <span>Symbol</span>
              <span>Side</span>
              <span>Notional</span>
              <span>Status</span>
              <span>Fill</span>
              <span>Environment</span>
              <span>As of</span>
            </div>
            {orderRows.map((order) => (
              <div className="table-row" key={order.id}>
                <PortfolioTableCell label="Source">
                  {order.source}
                </PortfolioTableCell>
                <PortfolioTableCell label="Symbol">
                  {order.symbol}
                </PortfolioTableCell>
                <PortfolioTableCell label="Side">
                  {order.side}
                </PortfolioTableCell>
                <PortfolioTableCell label="Notional">
                  {order.notional}
                </PortfolioTableCell>
                <PortfolioTableCell label="Status">
                  <StatusChip
                    label={formatCredentialStatus(order.status)}
                    tone={getTradeDeskOrderTone(order.status)}
                  />
                </PortfolioTableCell>
                <PortfolioTableCell label="Fill">
                  {order.filledQuantity} @ {order.averageFillPrice}
                </PortfolioTableCell>
                <PortfolioTableCell label="Environment">
                  <StatusChip
                    label={getTradeDeskEnvironmentLabel(order.environment)}
                    tone={
                      order.environment === "paper"
                        ? "good"
                        : order.environment === "manual"
                          ? "neutral"
                          : "warn"
                    }
                  />
                </PortfolioTableCell>
                <PortfolioTableCell label="As of">
                  {formatDate(order.submittedAt)}
                </PortfolioTableCell>
              </div>
            ))}
          </div>
        )}
      </section>

      <section
        className="trade-desk-freshness"
        aria-label="Trade desk data freshness"
      >
        <div>
          <strong>Data freshness and partial state</strong>
          <span>
            {dataWarningCount === 0
              ? "All visible account, holding, and order records are fresh."
              : `${staleAccounts.length} account route${staleAccounts.length === 1 ? "" : "s"}, ${staleHoldings.length} holding row${staleHoldings.length === 1 ? "" : "s"}, ${staleOrders.length} order row${staleOrders.length === 1 ? "" : "s"}, ${unreconciledSnapshots.length} unreconciled snapshot${unreconciledSnapshots.length === 1 ? "" : "s"}, and ${snapshotHealthWarnings.length + (snapshotCoverageIncomplete ? 1 : 0)} sync warning${snapshotHealthWarnings.length + (snapshotCoverageIncomplete ? 1 : 0) === 1 ? "" : "s"} need attention.`}
          </span>
        </div>
        <StatusChip
          label={
            dataWarningCount === 0 ? "Fresh" : "Review before relying on totals"
          }
          tone={dataWarningCount === 0 ? "good" : "warn"}
        />
      </section>
    </section>
  );
}

function PortfolioManagementScreen({
  account,
  canManageBrokerCredentials,
  alerts,
  backtest,
  brokerCredentials,
  brokerIntegrationSetups,
  connectedAccounts,
  deployments,
  jobs,
  onConnectAlpaca,
  onConnectDiscoveredSchwab,
  onConnectDiscoveredRobinhood,
  onConnectRobinhood,
  onDiscoverRobinhoodCrypto,
  onDiscoverSchwabOAuth,
  onStartSchwabOAuth,
  onValidateBrokerCredential,
  onSyncBrokerCredential,
  onUpdateBrokerCredential,
  onRemoveBrokerCredential,
  onNavigate,
  performanceAttribution,
  snapshots: apiSnapshots,
  strategies,
  brokerCredentialValidationStates,
  brokerCredentialSyncStates,
}: {
  account?: PlatformAccountView;
  canManageBrokerCredentials: boolean;
  alerts: AlertSummary[];
  backtest?: Backtest;
  brokerCredentials: BrokerCredential[];
  brokerIntegrationSetups: BrokerIntegrationSetup[];
  connectedAccounts: ConnectedAccount[];
  deployments: Deployment[];
  jobs: Job[];
  onConnectAlpaca: (
    input: AlpacaBrokerCredentialInput,
  ) => Promise<BrokerCredential>;
  onConnectDiscoveredSchwab: (
    input: SchwabOAuthConnectDiscoveredInput,
  ) => Promise<void>;
  onConnectDiscoveredRobinhood: (
    input: RobinhoodCryptoConnectDiscoveredInput,
  ) => Promise<void>;
  onConnectRobinhood: (input: RobinhoodBrokerCredentialInput) => Promise<void>;
  onDiscoverRobinhoodCrypto: (
    input: RobinhoodCryptoDiscoveryInput,
  ) => Promise<RobinhoodCryptoAccountDiscoveryResponse>;
  onDiscoverSchwabOAuth: (
    input: SchwabOAuthDiscoveryInput,
  ) => Promise<SchwabOAuthAccountDiscoveryResponse>;
  onStartSchwabOAuth: (
    input: SchwabOAuthStartInput,
  ) => Promise<SchwabOAuthStartResponse>;
  onValidateBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<BrokerCredentialValidation | null>;
  onSyncBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<PortfolioSnapshot | null>;
  onUpdateBrokerCredential: (
    credential: BrokerCredential,
    body: UpdateBrokerCredentialRequest,
  ) => Promise<BrokerCredential>;
  onRemoveBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<BrokerCredential>;
  onNavigate: (screen: ScreenId) => void;
  performanceAttribution: PerformanceAttribution | null;
  snapshots: PortfolioSnapshot[];
  strategies: Strategy[];
  brokerCredentialValidationStates: Readonly<
    Record<string, RequestState<BrokerCredentialValidation>>
  >;
  brokerCredentialSyncStates: Readonly<
    Record<string, RequestState<PortfolioSnapshot>>
  >;
}) {
  const [activePortfolioView, setActivePortfolioView] = useState<
    "overview" | "accounts" | "evidence"
  >("overview");
  const [isAddOverlayOpen, setIsAddOverlayOpen] = useState(false);

  if (!account) {
    return <EmptyState label="No platform account selected." />;
  }

  const failedJobs = jobs.filter((job) => job.status === "failed").length;
  const latestConfidence = strategies[0]?.latestConfidence;
  const tradingModeGroups = groupAccountsByTradingMode(connectedAccounts);
  const selectedStrategy =
    strategies.find(
      (strategy) => strategy.strategyType === "single_stock_vs_cash",
    ) ?? strategies[0];
  const selectedConnectedAccount =
    connectedAccounts.find(
      (connectedAccount) => connectedAccount.platformAccountId === account.id,
    ) ?? connectedAccounts[0];
  const portfolioDecision = selectedStrategy
    ? buildDecisionSummary(selectedStrategy, selectedConnectedAccount)
    : undefined;
  const portfolioDecisionReadinessItems = portfolioDecision
    ? buildDecisionPreviewReadinessItems(portfolioDecision)
    : [];
  const portfolioDecisionBlockedCount = portfolioDecisionReadinessItems.filter(
    (item) => item.status === "blocked",
  ).length;
  const portfolioDecisionReadyCount = portfolioDecisionReadinessItems.filter(
    (item) => item.status === "complete",
  ).length;
  const snapshots =
    apiSnapshots.length > 0
      ? apiSnapshots.map((snapshot) => ({
          id: snapshot.id,
          accountName:
            connectedAccounts.find(
              (connectedAccount) =>
                connectedAccount.id === snapshot.connectedFinancialAccountId,
            )?.nickname ?? snapshot.connectedFinancialAccountId,
          account: connectedAccounts.find(
            (connectedAccount) =>
              connectedAccount.id === snapshot.connectedFinancialAccountId,
          ),
          totalEquity: snapshot.totalEquity,
          cash: snapshot.cashBalance,
          stockMarketValue: snapshot.stockMarketValue,
          cashAllocationPct: snapshot.cashAllocationPct,
          freshness: snapshot.freshnessStatus,
          reconciliation: snapshot.reconciliationStatus,
          holdings: snapshot.holdings,
        }))
      : connectedAccounts.map((connectedAccount) => ({
          id: `snap-${connectedAccount.id}`,
          accountName: connectedAccount.nickname,
          account: connectedAccount as ConnectedAccount | undefined,
          totalEquity: connectedAccount.equity,
          cash: connectedAccount.cash,
          stockMarketValue: getStockMarketValue(connectedAccount),
          cashAllocationPct: getAllocationPct(
            connectedAccount.cash,
            connectedAccount.equity,
          ),
          freshness: connectedAccount.freshness,
          reconciliation: connectedAccount.reconciliationStatus,
          holdings: getNormalizedHoldings(connectedAccount),
        }));
  const snapshotHoldings = snapshots.flatMap((snapshot) => snapshot.holdings);

  return (
    <div className="stack portfolio-screen">
      <PortfolioModeSummary accounts={connectedAccounts} />
      <UnifiedStockTradeDesk
        account={account}
        connectedAccounts={connectedAccounts}
        deployments={deployments}
        performanceAttribution={performanceAttribution}
        snapshots={apiSnapshots}
        strategies={strategies}
      />
      <TaskViewTabs
        activeId={activePortfolioView}
        onChange={(view) =>
          setActivePortfolioView(view as typeof activePortfolioView)
        }
        tabs={[
          {
            id: "overview",
            label: "Overview",
            description: "Allocation, activity, and guardrails",
          },
          {
            id: "accounts",
            label: "Accounts",
            description: "Broker routes and balances",
            badge: `${connectedAccounts.length + brokerCredentials.length}`,
          },
          {
            id: "evidence",
            label: "Evidence",
            description: "Snapshots and holdings detail",
            badge: `${snapshots.length}`,
          },
        ]}
      />
      {activePortfolioView === "overview" && (
        <div className="portfolio-dashboard-grid">
          <section className="surface">
            <div className="panel-heading">
              <h3>Allocation</h3>
              <StatusChip
                label={account.killSwitch === "inactive" ? "tradable" : "armed"}
                tone={account.killSwitch === "inactive" ? "good" : "warn"}
              />
            </div>
            {tradingModeGroups.length === 0 ? (
              <HoldingAllocationList holdings={[]} />
            ) : (
              tradingModeGroups.map((group) => (
                <div className="allocation-mode-group" key={group.mode}>
                  <AccountModeBadge
                    mode={group.mode}
                    readOnly={
                      group.mode === "live" &&
                      group.accounts.every(
                        (connectedAccount) =>
                          connectedAccount.kind === "live_read_only",
                      )
                    }
                  />
                  <HoldingAllocationList
                    holdings={group.accounts.flatMap(getNormalizedHoldings)}
                  />
                </div>
              ))
            )}
          </section>
          <section className="surface">
            <div className="panel-heading">
              <h3>Activity</h3>
              <span className="step-indicator">{deployments.length} live</span>
            </div>
            <div className="portfolio-stat-list">
              <div>
                <span>Latest backtest</span>
                <strong>{backtest?.strategyName ?? "None"}</strong>
              </div>
              <div>
                <span>Backtest status</span>
                <strong>{backtest?.status ?? "No jobs"}</strong>
              </div>
              <div>
                <span>Latest confidence</span>
                <strong>
                  {latestConfidence
                    ? `${latestConfidence.label} ${latestConfidence.score}/100`
                    : "No snapshot"}
                </strong>
              </div>
              <div>
                <span>Failed jobs</span>
                <strong>{failedJobs}</strong>
              </div>
              <div>
                <span>Open alerts</span>
                <strong>{alerts.length}</strong>
              </div>
              <div>
                <span>Strategies</span>
                <strong>{strategies.length}</strong>
              </div>
            </div>
            <div className="action-row">
              <button
                className="secondary-action"
                onClick={() => onNavigate("connected-accounts")}
                type="button"
              >
                View accounts
              </button>
              <button
                className="secondary-action"
                onClick={() => onNavigate("portfolio-snapshots")}
                type="button"
              >
                View snapshots
              </button>
            </div>
          </section>
          <section className="surface portfolio-decision-panel">
            <div className="panel-heading">
              <div>
                <h3>Current Decision Status</h3>
                <p className="body-copy">
                  See whether the active strategy has enough portfolio context
                  to move toward an order preview.
                </p>
              </div>
              <div className="status-stack">
                <StatusChip
                  label={
                    portfolioDecision?.orderIntentAllowed
                      ? "Preview eligible"
                      : portfolioDecision
                        ? "Review needed"
                        : "Not ready"
                  }
                  tone={
                    portfolioDecision?.orderIntentAllowed
                      ? "good"
                      : portfolioDecisionBlockedCount > 0
                        ? getReadinessSummaryTone(
                            portfolioDecisionReadinessItems,
                          )
                        : "neutral"
                  }
                />
                {portfolioDecision && (
                  <StatusChip
                    label={getReadinessSummaryLabel(
                      portfolioDecisionReadinessItems,
                    )}
                    tone={getReadinessSummaryTone(
                      portfolioDecisionReadinessItems,
                    )}
                  />
                )}
              </div>
            </div>
            {portfolioDecision &&
            selectedStrategy &&
            selectedConnectedAccount ? (
              <>
                <div className="summary-grid portfolio-decision-metrics">
                  <Metric label="Strategy" value={selectedStrategy.name} />
                  <Metric
                    label="Action"
                    value={
                      <StatusChip
                        label={portfolioDecision.action}
                        tone={getDecisionTone(portfolioDecision.action)}
                      />
                    }
                  />
                  <Metric
                    label="Stock drift"
                    value={formatPercent(portfolioDecision.driftPct)}
                  />
                  <Metric
                    label="Confidence"
                    value={`${portfolioDecision.confidenceSnapshot.label} ${portfolioDecision.confidenceSnapshot.score}/100`}
                  />
                </div>
                <CompactReadinessGrid
                  className="decision-readiness-grid portfolio-decision-readiness"
                  items={portfolioDecisionReadinessItems}
                />
                <div className="portfolio-decision-footer">
                  <div className="status-stack">
                    <StatusChip
                      label={`${portfolioDecisionReadyCount}/${portfolioDecisionReadinessItems.length} ready`}
                      tone={
                        portfolioDecisionReadyCount ===
                        portfolioDecisionReadinessItems.length
                          ? "good"
                          : "neutral"
                      }
                    />
                    {portfolioDecision.reasonCodes.map((reasonCode) => (
                      <StatusChip
                        key={reasonCode}
                        label={formatTradeCallLabel(reasonCode)}
                      />
                    ))}
                  </div>
                  <TechnicalCodeDetails
                    label="Decision reason codes"
                    codes={portfolioDecision.reasonCodes}
                  />
                  <div className="action-row">
                    <button
                      className="secondary-action"
                      onClick={() => onNavigate("decision-workspace")}
                      type="button"
                    >
                      Open decision workspace
                    </button>
                    <button
                      className="secondary-action"
                      onClick={() =>
                        onNavigate(
                          portfolioDecision.orderIntentAllowed
                            ? "order-preview"
                            : portfolioDecisionBlockedCount > 0
                              ? "portfolio-snapshots"
                              : "strategy-detail",
                        )
                      }
                      type="button"
                    >
                      {portfolioDecision.orderIntentAllowed
                        ? "Open order preview"
                        : portfolioDecisionBlockedCount > 0
                          ? "Review snapshots"
                          : "Review strategy"}
                    </button>
                  </div>
                </div>
              </>
            ) : (
              <div className="portfolio-decision-empty">
                <p className="body-copy">
                  A supported strategy and connected account are required before
                  the dashboard can compute decision readiness.
                </p>
                <div className="action-row">
                  <button
                    className="secondary-action"
                    onClick={() => onNavigate("strategy-builder")}
                    type="button"
                  >
                    Create strategy
                  </button>
                  <button
                    className="secondary-action"
                    onClick={() => onNavigate("connected-accounts")}
                    type="button"
                  >
                    Connect account
                  </button>
                </div>
              </div>
            )}
          </section>
          <section className="surface">
            <div className="panel-heading">
              <h3>Guardrails</h3>
              <StatusChip label={account.killSwitch} />
            </div>
            <div className="guardrail-list">
              <div>
                <span>Max strategy allocation</span>
                <strong>{account.riskLimits.maxStrategyAllocation}</strong>
              </div>
              <div>
                <span>Max single position</span>
                <strong>{account.riskLimits.maxSinglePosition}</strong>
              </div>
              <div>
                <span>Minimum cash buffer</span>
                <strong>{account.riskLimits.minCashBuffer}</strong>
              </div>
              <div>
                <span>Connected accounts</span>
                <strong>{connectedAccounts.length}</strong>
              </div>
            </div>
          </section>
        </div>
      )}
      {activePortfolioView === "accounts" && (
        <>
          <BrokerConnectionPanel
            canManageBrokerCredentials={canManageBrokerCredentials}
            brokerCredentials={brokerCredentials}
            brokerIntegrationSetups={brokerIntegrationSetups}
            connectedAccounts={connectedAccounts}
            onOpenAddOverlay={() => setIsAddOverlayOpen(true)}
            onValidateBrokerCredential={onValidateBrokerCredential}
            onSyncBrokerCredential={onSyncBrokerCredential}
            onUpdateBrokerCredential={onUpdateBrokerCredential}
            onRemoveBrokerCredential={onRemoveBrokerCredential}
            brokerCredentialValidationStates={brokerCredentialValidationStates}
            brokerCredentialSyncStates={brokerCredentialSyncStates}
          />
          <section className="surface portfolio-unified-section">
            <div className="panel-heading">
              <h3>Accounts</h3>
              <span className="step-indicator">
                {connectedAccounts.length} connected
              </span>
            </div>
            <div className="account-card-grid">
              {sortAccountsByTradingMode(connectedAccounts).map(
                (connectedAccount) => (
                  <section
                    className={`account-card account-card-${getTradingMode(connectedAccount.kind)}`}
                    key={connectedAccount.id}
                  >
                    <div className="account-card-header">
                      <div>
                        <span>{connectedAccount.provider}</span>
                        <strong>{connectedAccount.nickname}</strong>
                        <ConnectedAccountModeBadge account={connectedAccount} />
                      </div>
                      <StatusChip
                        label={connectedAccount.freshness}
                        tone={
                          connectedAccount.freshness === "fresh"
                            ? "good"
                            : "warn"
                        }
                      />
                    </div>
                    <div className="account-card-value">
                      <span>Equity</span>
                      <strong>{formatCurrency(connectedAccount.equity)}</strong>
                    </div>
                    <div className="allocation-meter compact-meter">
                      <div
                        className="allocation-meter-bar"
                        style={{
                          gridTemplateColumns: `${Math.max(
                            getAllocationPct(
                              getStockMarketValue(connectedAccount),
                              connectedAccount.equity,
                            ),
                            0.01,
                          )}fr ${Math.max(
                            getAllocationPct(
                              connectedAccount.cash,
                              connectedAccount.equity,
                            ),
                            0.01,
                          )}fr`,
                        }}
                      >
                        <span className="allocation-stock" />
                        <span className="allocation-cash" />
                      </div>
                      <div className="allocation-meter-legend">
                        <span>
                          {formatCurrency(
                            getStockMarketValue(connectedAccount),
                          )}
                        </span>
                        <span>
                          {formatCurrency(connectedAccount.cash)} cash
                        </span>
                      </div>
                    </div>
                  </section>
                ),
              )}
            </div>
            <div className="table account-table responsive-portfolio-table">
              <div className="table-row table-head">
                <span>Name</span>
                <span>Type</span>
                <span>Equity</span>
                <span>Cash</span>
                <span>Latest request</span>
                <span>State</span>
              </div>
              {sortAccountsByTradingMode(connectedAccounts).map(
                (connectedAccount) => {
                  const requestId = connectedAccount.requestMetadata.find(
                    (metadata) => metadata.endpoint === "/v2/positions",
                  )?.requestId;
                  return (
                    <div className="table-row" key={connectedAccount.id}>
                      <PortfolioTableCell label="Name">
                        {connectedAccount.nickname}
                      </PortfolioTableCell>
                      <PortfolioTableCell label="Type">
                        <ConnectedAccountModeBadge account={connectedAccount} />
                      </PortfolioTableCell>
                      <PortfolioTableCell label="Equity">
                        {formatCurrency(connectedAccount.equity)}
                      </PortfolioTableCell>
                      <PortfolioTableCell label="Cash">
                        {formatCurrency(connectedAccount.cash)}
                      </PortfolioTableCell>
                      <PortfolioTableCell label="Latest request">
                        {requestId === undefined ? (
                          "not synced"
                        ) : (
                          <AttributionIdentifiers
                            ids={[requestId]}
                            label="request"
                          />
                        )}
                      </PortfolioTableCell>
                      <PortfolioTableCell
                        label="State"
                        valueClassName="status-stack"
                      >
                        <StatusChip
                          label={connectedAccount.freshness}
                          tone={
                            connectedAccount.freshness === "fresh"
                              ? "good"
                              : "warn"
                          }
                        />
                        <StatusChip
                          label={connectedAccount.reconciliationStatus}
                          tone={
                            connectedAccount.reconciliationStatus ===
                            "reconciled"
                              ? "good"
                              : "warn"
                          }
                        />
                        <small>
                          {connectedAccount.lastSuccessfulRefreshAt
                            ? `last success ${formatDate(connectedAccount.lastSuccessfulRefreshAt)}`
                            : "no successful refresh"}
                        </small>
                        <small>
                          {connectedAccount.lastAttemptedRefreshAt
                            ? `last attempt ${formatDate(connectedAccount.lastAttemptedRefreshAt)}`
                            : "no refresh attempt"}
                        </small>
                        {connectedAccount.syncError && (
                          <small>{connectedAccount.syncError}</small>
                        )}
                      </PortfolioTableCell>
                    </div>
                  );
                },
              )}
            </div>
          </section>
        </>
      )}
      {activePortfolioView === "evidence" && (
        <>
          <section className="surface portfolio-unified-section">
            <div className="panel-heading">
              <h3>Snapshot Evidence</h3>
              <span className="step-indicator">
                {snapshots.length} snapshots
              </span>
            </div>
            <details className="portfolio-evidence-summary">
              <summary>Show allocation overview</summary>
              <HoldingAllocationList holdings={snapshotHoldings} />
            </details>
            <div className="table snapshot-table responsive-portfolio-table">
              <div className="table-row table-head">
                <span>Account</span>
                <span>Equity</span>
                <span>Cash</span>
                <span>Cash %</span>
                <span>Freshness</span>
                <span>Reconciled</span>
              </div>
              {snapshots.map((snapshot) => (
                <div className="table-row" key={snapshot.id}>
                  <PortfolioTableCell
                    label="Account"
                    valueClassName="account-name-cell"
                  >
                    {snapshot.accountName}
                    {snapshot.account && (
                      <ConnectedAccountModeBadge account={snapshot.account} />
                    )}
                  </PortfolioTableCell>
                  <PortfolioTableCell label="Equity">
                    {formatCurrency(snapshot.totalEquity)}
                  </PortfolioTableCell>
                  <PortfolioTableCell label="Cash">
                    {formatCurrency(snapshot.cash)}
                  </PortfolioTableCell>
                  <PortfolioTableCell label="Cash %">
                    {formatPercent(snapshot.cashAllocationPct)}
                  </PortfolioTableCell>
                  <PortfolioTableCell label="Freshness">
                    <StatusChip
                      label={snapshot.freshness}
                      tone={snapshot.freshness === "fresh" ? "good" : "warn"}
                    />
                  </PortfolioTableCell>
                  <PortfolioTableCell label="Reconciled">
                    <StatusChip
                      label={snapshot.reconciliation}
                      tone={
                        snapshot.reconciliation === "reconciled"
                          ? "good"
                          : "warn"
                      }
                    />
                  </PortfolioTableCell>
                </div>
              ))}
            </div>
          </section>
          <section className="surface portfolio-unified-section">
            <div className="panel-heading">
              <h3>Holdings Detail</h3>
              <span className="step-indicator">
                {snapshotHoldings.length} rows
              </span>
            </div>
            <details className="portfolio-evidence-summary">
              <summary>Show top holdings overview</summary>
            <div className="portfolio-position-list">
              {getTopHoldings(snapshotHoldings, 6).map((holding, index) => (
                <div
                  className="portfolio-position-card"
                  key={`${holding.symbol}-${index}`}
                >
                  <div>
                    <strong>{holding.symbol}</strong>
                    <span>{holding.holdingType}</span>
                  </div>
                  <div className="holding-row-meter">
                    <span
                      style={{
                        width: `${Math.min(holding.allocationPct, 100)}%`,
                      }}
                    />
                  </div>
                  <strong>{formatPercent(holding.allocationPct)}</strong>
                </div>
              ))}
            </div>
            </details>
            <div className="table positions portfolio-table responsive-portfolio-table">
              <div className="table-row table-head">
                <span>Account</span>
                <span>Symbol</span>
                <span>Qty</span>
                <span>Value</span>
                <span>Alloc</span>
                <span>Status</span>
              </div>
              {snapshots.flatMap((snapshot) =>
                snapshot.holdings.map((holding) => (
                  <div
                    className="table-row"
                    key={`${snapshot.id}-${holding.symbol}`}
                  >
                    <PortfolioTableCell label="Account">
                      {snapshot.accountName}
                    </PortfolioTableCell>
                    <PortfolioTableCell label="Symbol">
                      {holding.symbol}
                    </PortfolioTableCell>
                    <PortfolioTableCell label="Qty">
                      {holding.quantity ?? "-"}
                    </PortfolioTableCell>
                    <PortfolioTableCell label="Value">
                      {formatCurrency(holding.marketValue)}
                    </PortfolioTableCell>
                    <PortfolioTableCell label="Alloc">
                      {formatPercent(holding.allocationPct)}
                    </PortfolioTableCell>
                    <PortfolioTableCell label="Status">
                      <StatusChip
                        label={holding.dataStatus}
                        tone={holding.dataStatus === "fresh" ? "good" : "warn"}
                      />
                    </PortfolioTableCell>
                  </div>
                )),
              )}
            </div>
          </section>
        </>
      )}
      {isAddOverlayOpen && (
        <BrokerAccountOverlay
          brokerCredentials={brokerCredentials}
          brokerIntegrationSetups={brokerIntegrationSetups}
          onClose={() => setIsAddOverlayOpen(false)}
          onConnectAlpaca={onConnectAlpaca}
          onConnectDiscoveredSchwab={onConnectDiscoveredSchwab}
          onConnectDiscoveredRobinhood={onConnectDiscoveredRobinhood}
          onConnectRobinhood={onConnectRobinhood}
          onDiscoverRobinhoodCrypto={onDiscoverRobinhoodCrypto}
          onDiscoverSchwabOAuth={onDiscoverSchwabOAuth}
          onStartSchwabOAuth={onStartSchwabOAuth}
          onSyncBrokerCredential={onSyncBrokerCredential}
          onValidateBrokerCredential={onValidateBrokerCredential}
        />
      )}
    </div>
  );
}

function ConnectedAccountsScreen({
  accounts,
  brokerCredentials,
  brokerIntegrationSetups,
  canManageBrokerCredentials,
  onConnectAlpaca,
  onConnectDiscoveredSchwab,
  onConnectDiscoveredRobinhood,
  onConnectRobinhood,
  onDiscoverRobinhoodCrypto,
  onDiscoverSchwabOAuth,
  onStartSchwabOAuth,
  onValidateBrokerCredential,
  onSyncBrokerCredential,
  onUpdateBrokerCredential,
  onRemoveBrokerCredential,
  brokerCredentialValidationStates,
  brokerCredentialSyncStates,
}: {
  accounts: ConnectedAccount[];
  brokerCredentials: BrokerCredential[];
  brokerIntegrationSetups: BrokerIntegrationSetup[];
  canManageBrokerCredentials: boolean;
  onConnectAlpaca: (
    input: AlpacaBrokerCredentialInput,
  ) => Promise<BrokerCredential>;
  onConnectDiscoveredSchwab: (
    input: SchwabOAuthConnectDiscoveredInput,
  ) => Promise<void>;
  onConnectDiscoveredRobinhood: (
    input: RobinhoodCryptoConnectDiscoveredInput,
  ) => Promise<void>;
  onConnectRobinhood: (input: RobinhoodBrokerCredentialInput) => Promise<void>;
  onDiscoverRobinhoodCrypto: (
    input: RobinhoodCryptoDiscoveryInput,
  ) => Promise<RobinhoodCryptoAccountDiscoveryResponse>;
  onDiscoverSchwabOAuth: (
    input: SchwabOAuthDiscoveryInput,
  ) => Promise<SchwabOAuthAccountDiscoveryResponse>;
  onStartSchwabOAuth: (
    input: SchwabOAuthStartInput,
  ) => Promise<SchwabOAuthStartResponse>;
  onValidateBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<BrokerCredentialValidation | null>;
  onSyncBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<PortfolioSnapshot | null>;
  onUpdateBrokerCredential: (
    credential: BrokerCredential,
    body: UpdateBrokerCredentialRequest,
  ) => Promise<BrokerCredential>;
  onRemoveBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<BrokerCredential>;
  brokerCredentialValidationStates: Readonly<
    Record<string, RequestState<BrokerCredentialValidation>>
  >;
  brokerCredentialSyncStates: Readonly<
    Record<string, RequestState<PortfolioSnapshot>>
  >;
}) {
  const [activeAccountsView, setActiveAccountsView] = useState<
    "mapped" | "routing" | "evidence"
  >("mapped");
  const [isAddOverlayOpen, setIsAddOverlayOpen] = useState(false);
  const normalizedHoldings = accounts.flatMap((account) =>
    getNormalizedHoldings(account).map((holding) => ({
      ...holding,
      accountName: account.nickname,
      reconciliationStatus: account.reconciliationStatus,
    })),
  );

  return (
    <div className="stack">
      <PortfolioModeSummary accounts={accounts} />
      <TaskViewTabs
        activeId={activeAccountsView}
        onChange={(view) =>
          setActiveAccountsView(view as typeof activeAccountsView)
        }
        tabs={[
          {
            id: "mapped",
            label: "Mapped",
            description: "Balances and account status",
            badge: `${accounts.length}`,
          },
          {
            id: "routing",
            label: "Routing",
            description: "Add broker credentials",
            badge: `${brokerCredentials.length}`,
          },
          {
            id: "evidence",
            label: "Evidence",
            description: "Refresh metadata and holdings",
          },
        ]}
      />
      {activeAccountsView === "routing" && (
        <BrokerConnectionPanel
          canManageBrokerCredentials={canManageBrokerCredentials}
          brokerCredentials={brokerCredentials}
          brokerIntegrationSetups={brokerIntegrationSetups}
          connectedAccounts={accounts}
          onOpenAddOverlay={() => setIsAddOverlayOpen(true)}
          onValidateBrokerCredential={onValidateBrokerCredential}
          onSyncBrokerCredential={onSyncBrokerCredential}
          onUpdateBrokerCredential={onUpdateBrokerCredential}
          onRemoveBrokerCredential={onRemoveBrokerCredential}
          brokerCredentialValidationStates={brokerCredentialValidationStates}
          brokerCredentialSyncStates={brokerCredentialSyncStates}
        />
      )}
      {activeAccountsView === "mapped" && (
        <>
          <div className="account-card-grid">
            {sortAccountsByTradingMode(accounts).map((account) => (
              <section
                className={`account-card account-card-${getTradingMode(account.kind)}`}
                key={account.id}
              >
                <div className="account-card-header">
                  <div>
                    <span>{account.provider}</span>
                    <strong>{account.nickname}</strong>
                    <ConnectedAccountModeBadge account={account} />
                  </div>
                  <StatusChip
                    label={account.freshness}
                    tone={account.freshness === "fresh" ? "good" : "warn"}
                  />
                </div>
                <div className="account-card-value">
                  <span>Equity</span>
                  <strong>{formatCurrency(account.equity)}</strong>
                </div>
                <div className="allocation-meter compact-meter">
                  <div
                    className="allocation-meter-bar"
                    style={{
                      gridTemplateColumns: `${Math.max(
                        getAllocationPct(
                          getStockMarketValue(account),
                          account.equity,
                        ),
                        0.01,
                      )}fr ${Math.max(
                        getAllocationPct(account.cash, account.equity),
                        0.01,
                      )}fr`,
                    }}
                  >
                    <span className="allocation-stock" />
                    <span className="allocation-cash" />
                  </div>
                  <div className="allocation-meter-legend">
                    <span>{formatCurrency(getStockMarketValue(account))}</span>
                    <span>{formatCurrency(account.cash)} cash</span>
                  </div>
                </div>
              </section>
            ))}
          </div>
          <section className="surface">
            <h3>Connected Financial Accounts</h3>
            <div className="table account-table">
              <div className="table-row table-head">
                <span>Name</span>
                <span>Type</span>
                <span>Equity</span>
                <span>Cash</span>
                <span>Latest request</span>
                <span>State</span>
              </div>
              {sortAccountsByTradingMode(accounts).map((account) => (
                <div className="table-row" key={account.id}>
                  <span>{account.nickname}</span>
                  <span>
                    <ConnectedAccountModeBadge account={account} />
                  </span>
                  <span>{formatCurrency(account.equity)}</span>
                  <span>{formatCurrency(account.cash)}</span>
                  <span>
                    {account.requestMetadata.find(
                      (metadata) => metadata.endpoint === "/v2/positions",
                    )?.requestId ?? "not synced"}
                  </span>
                  <span className="status-stack">
                    <StatusChip
                      label={account.freshness}
                      tone={account.freshness === "fresh" ? "good" : "warn"}
                    />
                    <StatusChip
                      label={account.reconciliationStatus}
                      tone={
                        account.reconciliationStatus === "reconciled"
                          ? "good"
                          : "warn"
                      }
                    />
                  </span>
                </div>
              ))}
            </div>
          </section>
        </>
      )}
      {activeAccountsView === "evidence" && (
        <>
          <section className="surface">
            <h3>Alpaca Refresh Evidence</h3>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Account</span>
                <span>Endpoint</span>
                <span>Stored</span>
              </div>
              {accounts.flatMap((account) =>
                account.requestMetadata.map((metadata) => (
                  <div
                    className="table-row"
                    key={`${account.id}-${metadata.requestId}`}
                  >
                    <span>{account.nickname}</span>
                    <span>{metadata.endpoint}</span>
                    <span>
                      {metadata.rawPayloadStored
                        ? "raw payload stored"
                        : "metadata only"}
                    </span>
                  </div>
                )),
              )}
            </div>
          </section>
          <section className="surface">
            <h3>Normalized Holdings</h3>
            <div className="portfolio-position-list">
              {getTopHoldings(normalizedHoldings, 6).map((holding, index) => (
                <div
                  className="portfolio-position-card"
                  key={`${holding.symbol}-${index}`}
                >
                  <div>
                    <strong>{holding.symbol}</strong>
                    <span>{holding.holdingType}</span>
                  </div>
                  <div className="holding-row-meter">
                    <span
                      style={{
                        width: `${Math.min(holding.allocationPct, 100)}%`,
                      }}
                    />
                  </div>
                  <strong>{formatPercent(holding.allocationPct)}</strong>
                </div>
              ))}
            </div>
            <div className="table positions portfolio-table">
              <div className="table-row table-head">
                <span>Account</span>
                <span>Symbol</span>
                <span>Quantity</span>
                <span>Market value</span>
                <span>Allocation</span>
                <span>Status</span>
              </div>
              {normalizedHoldings.map((holding) => (
                <div
                  className="table-row"
                  key={`${holding.accountName}-${holding.symbol}`}
                >
                  <span>{holding.accountName}</span>
                  <span>{holding.symbol}</span>
                  <span>{holding.quantity ?? "n/a"}</span>
                  <span>{formatCurrency(holding.marketValue)}</span>
                  <span>{formatPercent(holding.allocationPct)}</span>
                  <span>
                    <StatusChip
                      label={holding.dataStatus}
                      tone={holding.dataStatus === "fresh" ? "good" : "warn"}
                    />
                  </span>
                </div>
              ))}
            </div>
          </section>
        </>
      )}
      {isAddOverlayOpen && (
        <BrokerAccountOverlay
          brokerCredentials={brokerCredentials}
          brokerIntegrationSetups={brokerIntegrationSetups}
          onClose={() => setIsAddOverlayOpen(false)}
          onConnectAlpaca={onConnectAlpaca}
          onConnectDiscoveredSchwab={onConnectDiscoveredSchwab}
          onConnectDiscoveredRobinhood={onConnectDiscoveredRobinhood}
          onConnectRobinhood={onConnectRobinhood}
          onDiscoverRobinhoodCrypto={onDiscoverRobinhoodCrypto}
          onDiscoverSchwabOAuth={onDiscoverSchwabOAuth}
          onStartSchwabOAuth={onStartSchwabOAuth}
          onSyncBrokerCredential={onSyncBrokerCredential}
          onValidateBrokerCredential={onValidateBrokerCredential}
        />
      )}
    </div>
  );
}

function BrokerConnectionPanel({
  canManageBrokerCredentials,
  brokerCredentials,
  brokerIntegrationSetups,
  connectedAccounts,
  onOpenAddOverlay,
  onValidateBrokerCredential,
  onSyncBrokerCredential,
  onUpdateBrokerCredential,
  onRemoveBrokerCredential,
  brokerCredentialValidationStates,
  brokerCredentialSyncStates,
}: {
  canManageBrokerCredentials: boolean;
  brokerCredentials: BrokerCredential[];
  brokerIntegrationSetups: BrokerIntegrationSetup[];
  connectedAccounts: ConnectedAccount[];
  onOpenAddOverlay: () => void;
  onValidateBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<BrokerCredentialValidation | null>;
  onSyncBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<PortfolioSnapshot | null>;
  onUpdateBrokerCredential: (
    credential: BrokerCredential,
    body: UpdateBrokerCredentialRequest,
  ) => Promise<BrokerCredential>;
  onRemoveBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<BrokerCredential>;
  brokerCredentialValidationStates: Readonly<
    Record<string, RequestState<BrokerCredentialValidation>>
  >;
  brokerCredentialSyncStates: Readonly<
    Record<string, RequestState<PortfolioSnapshot>>
  >;
}) {
  const [actionFeedback, setActionFeedback] = useState<{
    tone: "good" | "warn" | "danger";
    message: string;
  } | null>(null);
  const [editingCredential, setEditingCredential] =
    useState<BrokerCredential | null>(null);
  const [pendingRemovalId, setPendingRemovalId] = useState<string | null>(null);
  const [isMutatingCredential, setIsMutatingCredential] = useState(false);
  const linkedRouteCount = connectedAccounts.length + brokerCredentials.length;

  async function validateCredential(credential: BrokerCredential) {
    setActionFeedback(null);
    try {
      const validation = await onValidateBrokerCredential(credential);
      if (!validation) {
        return;
      }
      if (validation.outcome === "validated") {
        setActionFeedback({
          tone: "good",
          message: `${getBrokerCredentialAccountLabel(credential)} validated. Balance sync is now unlocked for this route.`,
        });
      } else {
        setActionFeedback({
          tone: "danger",
          message: `${getBrokerCredentialAccountLabel(credential)} could not be validated. ${describeValidationFailure(validation)}`,
        });
      }
    } catch (error) {
      setActionFeedback({
        tone: "danger",
        message: accountOnboardingValidationFailure(error).message ?? "",
      });
    }
  }

  async function syncCredential(credential: BrokerCredential) {
    setActionFeedback(null);
    try {
      const snapshot = await onSyncBrokerCredential(credential);
      if (!snapshot) {
        return;
      }
      setActionFeedback({
        tone: "good",
        message: `${getBrokerCredentialAccountLabel(credential)} balances synced. The latest values now appear under Synced accounts.`,
      });
    } catch (error) {
      setActionFeedback({
        tone: "danger",
        message: safeAccountOnboardingError(error),
      });
    }
  }

  async function submitCredentialUpdate(
    event: FormEvent<HTMLFormElement>,
    credential: BrokerCredential,
  ) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const body: UpdateBrokerCredentialRequest = {
      isDefault: form.get("isDefault") === "on",
    };
    const fields = [
      "apiKey",
      "apiSecret",
      "appKey",
      "appSecret",
      "refreshToken",
      "redirectUri",
      "base64PrivateKey",
    ] as const;
    for (const field of fields) {
      const value = form.get(field);
      if (typeof value === "string" && value.trim()) {
        body[field] = value.trim();
      }
    }
    setIsMutatingCredential(true);
    setActionFeedback(null);
    try {
      await onUpdateBrokerCredential(credential, body);
      setEditingCredential(null);
      setActionFeedback({
        tone: "good",
        message: `${getBrokerCredentialAccountLabel(credential)} was updated. Validate the route again before syncing balances.`,
      });
    } catch (error) {
      setActionFeedback({
        tone: "danger",
        message: safeAccountOnboardingError(error),
      });
    } finally {
      setIsMutatingCredential(false);
    }
  }

  async function removeCredential(credential: BrokerCredential) {
    if (pendingRemovalId !== credential.id) {
      setPendingRemovalId(credential.id);
      return;
    }
    setIsMutatingCredential(true);
    setActionFeedback(null);
    try {
      await onRemoveBrokerCredential(credential);
      setEditingCredential((currentCredential) =>
        clearRemovedBrokerCredentialEditor(currentCredential, credential),
      );
      setPendingRemovalId(null);
      setActionFeedback({
        tone: "good",
        message: `${getBrokerCredentialAccountLabel(credential)} was removed from saved routes.`,
      });
    } catch (error) {
      setActionFeedback({
        tone: "danger",
        message: safeAccountOnboardingError(error),
      });
    } finally {
      setIsMutatingCredential(false);
    }
  }

  return (
    <section className="surface broker-connection-panel">
      <div className="panel-heading">
        <div>
          <h3>Link Trading Accounts</h3>
          <p className="body-copy">
            Manage broker routes and synced account balances from one place.
          </p>
        </div>
        <div className="status-stack">
          <StatusChip
            label={`${brokerCredentials.length} saved`}
            tone={brokerCredentials.length > 0 ? "good" : "neutral"}
          />
          <StatusChip label="Vault-backed" tone="good" />
          <button
            className="secondary-action"
            onClick={onOpenAddOverlay}
            type="button"
          >
            Add trading account
          </button>
        </div>
      </div>
      {linkedRouteCount === 0 ? (
        <div className="broker-empty-state">
          <div>
            <strong>No trading accounts linked</strong>
            <p className="body-copy">
              Add a broker route first. Balances and routing tables appear after
              an account exists.
            </p>
          </div>
          <button
            className="secondary-action"
            onClick={onOpenAddOverlay}
            type="button"
          >
            Add trading account
          </button>
        </div>
      ) : (
        <>
          <AccountBalanceOverview
            brokerCredentials={brokerCredentials}
            connectedAccounts={connectedAccounts}
          />
          {brokerCredentials.length > 0 && (
            <div className="broker-saved-routes">
              <div className="panel-heading">
                <div>
                  <h4 className="broker-subsection-title">
                    Saved broker routes
                  </h4>
                  <p className="body-copy">
                    Stored credentials and their validation, sync, and execution
                    readiness. Balances only appear once a route is synced.
                  </p>
                </div>
                <StatusChip
                  label={`${brokerCredentials.length} stored`}
                  tone="neutral"
                />
              </div>
              <div className="table broker-credentials-table responsive-portfolio-table">
                <div className="table-row table-head">
                  <span>Provider</span>
                  <span>Environment</span>
                  <span>Account</span>
                  <span>Readiness</span>
                  <span>Operations</span>
                  <span>Default</span>
                  <span>Last validated</span>
                  <span>Last used</span>
                  <span>Actions</span>
                </div>
                {brokerCredentials.map((credential) => {
                  const setup = brokerIntegrationSetups.find(
                    (integrationSetup) =>
                      integrationSetup.provider === credential.provider,
                  );
                  const isValidating = isRequestPending(
                    brokerCredentialValidationStates[credential.id] ??
                      idleRequestState<BrokerCredentialValidation>(),
                  );
                  const isSyncing = isRequestPending(
                    brokerCredentialSyncStates[credential.id] ??
                      idleRequestState<PortfolioSnapshot>(),
                  );
                  const canValidate = brokerCredentialCanValidate(
                    credential,
                    setup,
                  );
                  const canSync = brokerCredentialCanSyncWith(
                    credential,
                    setup,
                  );
                  const validationHelp = getValidationActionHelpText(
                    credential,
                    setup,
                  );
                  const syncHelp = getSyncActionHelpText(credential, setup);
                  return (
                    <div className="table-row" key={credential.id}>
                      <PortfolioTableCell label="Provider">
                        {getBrokerProviderLabel(credential.provider)}
                      </PortfolioTableCell>
                      <PortfolioTableCell label="Environment">
                        <AccountModeBadge
                          mode={credential.environment}
                          readOnly={
                            credential.environment === "live" &&
                            credential.executionStatus !== "ready"
                          }
                        />
                      </PortfolioTableCell>
                      <PortfolioTableCell label="Account">
                        {getBrokerCredentialAccountLabel(credential)}
                      </PortfolioTableCell>
                      <PortfolioTableCell
                        label="Readiness"
                        valueClassName="status-stack"
                      >
                        <StatusChip
                          label={formatCredentialStatus(
                            credential.readinessStatus,
                          )}
                          tone={getReadinessStatusTone(
                            credential.readinessStatus,
                          )}
                        />
                        <StatusChip
                          label={`Validation ${formatCredentialStatus(
                            credential.validationStatus,
                          )}`}
                          tone={getValidationStatusTone(
                            credential.validationStatus,
                          )}
                        />
                      </PortfolioTableCell>
                      <PortfolioTableCell
                        label="Operations"
                        valueClassName="status-stack"
                      >
                        <StatusChip
                          label={`Sync ${formatCredentialStatus(
                            credential.syncStatus,
                          )}`}
                          tone={getOperationalStatusTone(credential.syncStatus)}
                        />
                        <StatusChip
                          label={`Execution ${formatCredentialStatus(
                            credential.executionStatus,
                          )}`}
                          tone={getOperationalStatusTone(
                            credential.executionStatus,
                          )}
                        />
                      </PortfolioTableCell>
                      <PortfolioTableCell label="Default">
                        {credential.isDefault ? "default" : "secondary"}
                      </PortfolioTableCell>
                      <PortfolioTableCell label="Last validated">
                        {formatBrokerTimestamp(credential.lastValidatedAt)}
                      </PortfolioTableCell>
                      <PortfolioTableCell label="Last used">
                        {formatBrokerTimestamp(credential.lastUsedAt)}
                      </PortfolioTableCell>
                      <PortfolioTableCell
                        label="Actions"
                        valueClassName="broker-route-actions"
                      >
                        <span
                          className="broker-action-with-help"
                          title={validationHelp}
                        >
                          <button
                            aria-label={`${getBrokerCredentialValidationActionLabel(
                              credential,
                              setup,
                            )} ${getBrokerCredentialAccountLabel(credential)}`}
                            className="secondary-action broker-route-action-button"
                            disabled={!canValidate || isValidating}
                            onClick={() => void validateCredential(credential)}
                            type="button"
                          >
                            {isValidating
                              ? "Validating"
                              : getBrokerCredentialValidationActionLabel(
                                  credential,
                                  setup,
                                )}
                          </button>
                          {!canValidate && !isValidating && (
                            <span className="broker-action-help" role="note">
                              {validationHelp}
                            </span>
                          )}
                        </span>
                        <span
                          className="broker-action-with-help"
                          title={syncHelp}
                        >
                          <button
                            aria-label={`Sync ${getBrokerCredentialAccountLabel(
                              credential,
                            )}`}
                            className="secondary-action broker-route-action-button"
                            disabled={!canSync || isSyncing}
                            onClick={() => void syncCredential(credential)}
                            type="button"
                          >
                            {isSyncing ? "Syncing" : "Sync"}
                          </button>
                          {!canSync && !isSyncing && (
                            <span className="broker-action-help" role="note">
                              {syncHelp}
                            </span>
                          )}
                        </span>
                        {canManageBrokerCredentials && (
                          <>
                            <button
                              aria-label={`Edit ${getBrokerCredentialAccountLabel(
                                credential,
                              )}`}
                              className="secondary-action broker-route-action-button"
                              disabled={isMutatingCredential}
                              onClick={() => {
                                setPendingRemovalId(null);
                                setActionFeedback(null);
                                setEditingCredential(credential);
                              }}
                              type="button"
                            >
                              Edit
                            </button>
                            <button
                              aria-label={`${pendingRemovalId === credential.id ? "Confirm remove" : "Remove"} ${getBrokerCredentialAccountLabel(credential)}`}
                              className="secondary-action broker-route-action-button"
                              disabled={isMutatingCredential}
                              onClick={() => void removeCredential(credential)}
                              type="button"
                            >
                              {pendingRemovalId === credential.id
                                ? "Confirm remove"
                                : "Remove"}
                            </button>
                          </>
                        )}
                      </PortfolioTableCell>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
          {editingCredential && (
            <form
              key={getBrokerCredentialEditorKey(editingCredential.id)}
              className="broker-credential-editor"
              onSubmit={(event) =>
                void submitCredentialUpdate(event, editingCredential)
              }
            >
              <div className="panel-heading">
                <div>
                  <h4 className="broker-subsection-title">
                    Edit {getBrokerCredentialAccountLabel(editingCredential)}
                  </h4>
                  <p className="body-copy">
                    Leave secret fields blank to keep the stored value. New
                    secrets are sent only to the authenticated API.
                  </p>
                </div>
                <button
                  className="secondary-action"
                  onClick={() => setEditingCredential(null)}
                  type="button"
                >
                  Cancel
                </button>
              </div>
              <div className="broker-credential-editor-grid">
                {editingCredential.provider === "alpaca" && (
                  <>
                    <label>
                      API key
                      <input name="apiKey" type="password" autoComplete="off" />
                    </label>
                    <label>
                      API secret
                      <input
                        name="apiSecret"
                        type="password"
                        autoComplete="new-password"
                      />
                    </label>
                  </>
                )}
                {editingCredential.provider === "schwab" && (
                  <>
                    <label>
                      App key
                      <input name="appKey" type="password" autoComplete="off" />
                    </label>
                    <label>
                      App secret
                      <input
                        name="appSecret"
                        type="password"
                        autoComplete="new-password"
                      />
                    </label>
                    <label>
                      Refresh token
                      <input
                        name="refreshToken"
                        type="password"
                        autoComplete="new-password"
                      />
                    </label>
                    <label>
                      Redirect URI
                      <input name="redirectUri" type="url" autoComplete="off" />
                    </label>
                  </>
                )}
                {editingCredential.provider === "robinhood" && (
                  <>
                    <label>
                      API key
                      <input name="apiKey" type="password" autoComplete="off" />
                    </label>
                    <label>
                      Base64 private key
                      <input
                        name="base64PrivateKey"
                        type="password"
                        autoComplete="new-password"
                      />
                    </label>
                  </>
                )}
                <label className="checkbox-field">
                  <input
                    defaultChecked={editingCredential.isDefault}
                    name="isDefault"
                    type="checkbox"
                  />
                  Make this the default route
                </label>
              </div>
              <button
                className="primary-action"
                disabled={isMutatingCredential}
                type="submit"
              >
                {isMutatingCredential ? "Saving" : "Save changes"}
              </button>
            </form>
          )}
          {actionFeedback && (
            <div
              className={`broker-action-feedback tone-${actionFeedback.tone}`}
              role={actionFeedback.tone === "danger" ? "alert" : "status"}
            >
              <span aria-hidden="true" className="status-chip-dot" />
              <p>{actionFeedback.message}</p>
              <button
                aria-label="Dismiss message"
                className="broker-action-feedback-close"
                onClick={() => setActionFeedback(null)}
                type="button"
              >
                Dismiss
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function BrokerAccountOverlay({
  brokerCredentials,
  brokerIntegrationSetups,
  onClose,
  onConnectAlpaca,
  onConnectDiscoveredSchwab,
  onConnectDiscoveredRobinhood,
  onConnectRobinhood,
  onDiscoverRobinhoodCrypto,
  onDiscoverSchwabOAuth,
  onStartSchwabOAuth,
  onSyncBrokerCredential,
  onValidateBrokerCredential,
}: {
  brokerCredentials: BrokerCredential[];
  brokerIntegrationSetups: BrokerIntegrationSetup[];
  onClose: () => void;
  onSyncBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<PortfolioSnapshot | null>;
  onConnectAlpaca: (
    input: AlpacaBrokerCredentialInput,
  ) => Promise<BrokerCredential>;
  onConnectDiscoveredSchwab: (
    input: SchwabOAuthConnectDiscoveredInput,
  ) => Promise<void>;
  onConnectDiscoveredRobinhood: (
    input: RobinhoodCryptoConnectDiscoveredInput,
  ) => Promise<void>;
  onConnectRobinhood: (input: RobinhoodBrokerCredentialInput) => Promise<void>;
  onDiscoverRobinhoodCrypto: (
    input: RobinhoodCryptoDiscoveryInput,
  ) => Promise<RobinhoodCryptoAccountDiscoveryResponse>;
  onDiscoverSchwabOAuth: (
    input: SchwabOAuthDiscoveryInput,
  ) => Promise<SchwabOAuthAccountDiscoveryResponse>;
  onStartSchwabOAuth: (
    input: SchwabOAuthStartInput,
  ) => Promise<SchwabOAuthStartResponse>;
  onValidateBrokerCredential: (
    credential: BrokerCredential,
  ) => Promise<BrokerCredentialValidation | null>;
}) {
  const [selectedProvider, setSelectedProvider] =
    useState<BrokerProvider | null>(null);
  const [activeStep, setActiveStep] =
    useState<BrokerAccountOverlayStep>("provider");
  const [savedCredential, setSavedCredential] =
    useState<BrokerCredential | null>(null);
  const [validationState, setValidationState] =
    useState<AccountOnboardingValidationState>(idleAccountOnboardingValidation);
  const [isTabHidden, setIsTabHidden] = useState(false);
  const selectedSetup = selectedProvider
    ? brokerIntegrationSetups.find(
        (setup) => setup.provider === selectedProvider,
      )
    : null;
  const selectedCredentials = selectedProvider
    ? brokerCredentials.filter(
        (credential) => credential.provider === selectedProvider,
      )
    : [];
  const defaultCredential = selectedCredentials.find(
    (credential) => credential.isDefault,
  );
  const isRecommendedPaperRoute = selectedSetup?.provider === "alpaca";
  const completedSteps = new Set<string>();
  if (selectedSetup) {
    completedSteps.add("provider");
  }
  if (activeStep === "credentials" || activeStep === "activate") {
    completedSteps.add("safety");
  }
  if (activeStep === "activate") {
    completedSteps.add("credentials");
  }

  useEffect(() => {
    const handleVisibilityChange = () => {
      setIsTabHidden(
        accountOnboardingVisibilityState(document.visibilityState) === "hidden",
      );
    };
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () =>
      document.removeEventListener("visibilitychange", handleVisibilityChange);
  }, []);

  function selectProvider(provider: BrokerProvider) {
    setSelectedProvider(provider);
    setActiveStep("safety");
  }

  function goBackFromProviderDetail() {
    if (activeStep === "activate") {
      setActiveStep("credentials");
      return;
    }
    if (activeStep === "credentials") {
      setActiveStep("safety");
      return;
    }
    setSelectedProvider(null);
    setActiveStep("provider");
  }

  function restartProviderSelection() {
    if (
      !canRestartAccountOnboarding(Boolean(savedCredential), validationState)
    ) {
      return;
    }
    setSelectedProvider(null);
    setActiveStep("provider");
    setSavedCredential(null);
    setValidationState(idleAccountOnboardingValidation);
  }

  function handleAlpacaSaved(credential: BrokerCredential) {
    setSavedCredential(credential);
    setValidationState(idleAccountOnboardingValidation);
    setActiveStep("activate");
  }

  async function validateAndClose() {
    if (!savedCredential || validationState.status === "pending") {
      return;
    }

    setValidationState(pendingAccountOnboardingValidation());
    const accountLabel = getBrokerCredentialAccountLabel(savedCredential);
    const result = await validateAccountOnboardingRoute(
      accountLabel,
      () => onValidateBrokerCredential(savedCredential),
      describeValidationFailure,
    );
    if (
      result.status !== "success" ||
      !selectedSetup ||
      !brokerHasCapability(selectedSetup, "portfolio_sync")
    ) {
      setValidationState(result);
      return;
    }

    setValidationState({
      status: "pending",
      message: `${accountLabel} was validated. Syncing balances...`,
    });
    try {
      const snapshot = await onSyncBrokerCredential(savedCredential);
      setValidationState(
        snapshot
          ? syncedAccountOnboardingValidation(accountLabel, {
              totalEquity: formatCurrency(snapshot.totalEquity),
              cashBalance: formatCurrency(snapshot.cashBalance),
            })
          : result,
      );
    } catch (error) {
      setValidationState(
        unsyncedAccountOnboardingValidation(accountLabel, error),
      );
    }
  }

  return (
    <div className="account-overlay-backdrop" role="presentation">
      <section
        aria-labelledby="account-overlay-title"
        className="account-overlay"
        aria-modal="true"
        data-tab-visibility={isTabHidden ? "hidden" : "visible"}
        role="dialog"
      >
        <div className="panel-heading">
          <div>
            <h3 id="account-overlay-title">Add Trading Account</h3>
            <p className="body-copy">
              Choose a broker, then enter only the details required for that
              provider.
            </p>
          </div>
          <button
            aria-label="Close add account"
            className="icon-button"
            disabled={Boolean(
              savedCredential && !canCloseAccountOnboarding(validationState),
            )}
            onClick={() => {
              if (
                !savedCredential ||
                canCloseAccountOnboarding(validationState)
              ) {
                onClose();
              }
            }}
            type="button"
          >
            X
          </button>
        </div>
        {!selectedSetup ? (
          <>
            <OnboardingStepper
              activeStep={activeStep}
              completedSteps={completedSteps}
              steps={[
                { id: "provider", label: "Provider" },
                { id: "safety", label: "Safety review" },
                { id: "credentials", label: "Credentials" },
                { id: "activate", label: "Validate and sync" },
              ]}
            />
            <div className="overlay-step-panel">
              <div className="onboarding-step-intro">
                <strong>Step 1 - Choose a broker route</strong>
                <p className="body-copy">
                  Start with a paper route when possible. Live-capable providers
                  stay behind explicit provider setup and still require backend
                  validation before balances or execution are trusted.
                </p>
              </div>
              <div
                className="broker-provider-grid"
                aria-label="Broker providers"
              >
                {brokerIntegrationSetups.map((setup) => {
                  const availableCapabilities = brokerCapabilitySummary.filter(
                    (capability) => setup.capabilities.includes(capability),
                  ).length;
                  const savedCount = brokerCredentials.filter(
                    (credential) => credential.provider === setup.provider,
                  ).length;
                  const isRecommended = setup.provider === "alpaca";
                  return (
                    <button
                      className={
                        isRecommended
                          ? "broker-provider-card is-recommended"
                          : "broker-provider-card"
                      }
                      key={setup.provider}
                      onClick={() => selectProvider(setup.provider)}
                      type="button"
                    >
                      <div className="broker-provider-card-head">
                        <strong>{setup.label}</strong>
                        <span className="broker-provider-env">
                          {setup.supportedEnvironments.join(" / ")}
                        </span>
                      </div>
                      <p className="broker-provider-scope">
                        {setup.tradingScope}
                      </p>
                      <div className="broker-provider-card-foot">
                        <span className="broker-provider-meta">
                          {availableCapabilities} of{" "}
                          {brokerCapabilitySummary.length} features
                        </span>
                        {isRecommended && (
                          <span className="broker-provider-saved">
                            Recommended paper route
                          </span>
                        )}
                        {savedCount > 0 && (
                          <span className="broker-provider-saved">
                            {savedCount} saved
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </>
        ) : (
          <div className="broker-detail-workspace">
            <div className="broker-detail-header">
              <button
                className="secondary-action"
                onClick={goBackFromProviderDetail}
                type="button"
              >
                Back
              </button>
              <div className="broker-detail-title">
                <span>{selectedSetup.supportedEnvironments.join(" / ")}</span>
                <strong>{selectedSetup.label}</strong>
              </div>
              <details className="provider-info-menu">
                <summary aria-label={`${selectedSetup.label} setup details`}>
                  i
                </summary>
                <div>
                  <div className="broker-requirements">
                    <span>What you need</span>
                    <div>
                      {selectedSetup.requiredFields.map((field) => (
                        <strong key={field.key}>
                          {field.label}
                          {field.secret ? " (secret)" : ""}
                        </strong>
                      ))}
                    </div>
                  </div>
                  <dl className="definition-list">
                    <div>
                      <dt>Environments</dt>
                      <dd>{selectedSetup.supportedEnvironments.join(", ")}</dd>
                    </div>
                    <div>
                      <dt>Asset classes</dt>
                      <dd>{selectedSetup.supportedAssetClasses.join(", ")}</dd>
                    </div>
                    <div>
                      <dt>Capabilities</dt>
                      <dd className="status-stack">
                        {brokerCapabilitySummary.map((capability) => {
                          const available =
                            selectedSetup.capabilities.includes(capability);
                          return (
                            <StatusChip
                              key={capability}
                              label={`${
                                brokerCapabilityAvailabilityCopy[capability]
                                  .pending
                              }: ${
                                available ? "Available now" : "Not enabled yet"
                              }`}
                              tone={available ? "good" : "neutral"}
                            />
                          );
                        })}
                      </dd>
                    </div>
                    <div>
                      <dt>Official docs</dt>
                      <dd>
                        <a
                          href={selectedSetup.officialDocsUrl}
                          rel="noreferrer"
                          target="_blank"
                        >
                          Open official documentation
                        </a>
                      </dd>
                    </div>
                  </dl>
                  <ol className="setup-list">
                    {selectedSetup.setupSteps.map((step) => (
                      <li key={step}>{step}</li>
                    ))}
                  </ol>
                  {selectedSetup.limitations.length > 0 && (
                    <div className="status-stack">
                      {selectedSetup.limitations.map((limitation) => (
                        <StatusChip
                          key={limitation}
                          label={limitation}
                          tone="warn"
                        />
                      ))}
                    </div>
                  )}
                </div>
              </details>
            </div>
            <OnboardingStepper
              activeStep={activeStep}
              completedSteps={completedSteps}
              steps={[
                { id: "provider", label: "Provider" },
                { id: "safety", label: "Safety review" },
                { id: "credentials", label: "Credentials" },
                { id: "activate", label: "Validate and sync" },
              ]}
            />
            {activeStep === "safety" && (
              <div className="overlay-step-panel">
                <div className="broker-safety-grid">
                  <section className="broker-safety-copy">
                    <div className="onboarding-step-intro">
                      <strong>Step 2 - Confirm route safety</strong>
                      <p className="body-copy">
                        Review what this route can do before entering secrets.
                        Credentials are stored server-side; the browser only
                        sends them to the Stakes API during this setup step.
                      </p>
                    </div>
                    <div className="status-stack">
                      <StatusChip
                        label={
                          isRecommendedPaperRoute
                            ? "Paper route recommended"
                            : "Live-capable route"
                        }
                        tone={isRecommendedPaperRoute ? "good" : "warn"}
                      />
                      <StatusChip
                        label={
                          brokerHasCapability(selectedSetup, "portfolio_sync")
                            ? "Balance sync supported"
                            : "Balance sync not enabled"
                        }
                        tone={
                          brokerHasCapability(selectedSetup, "portfolio_sync")
                            ? "good"
                            : "neutral"
                        }
                      />
                      <StatusChip
                        label={
                          brokerHasCapability(selectedSetup, "paper_trading")
                            ? "Paper trading available"
                            : "Paper trading unavailable"
                        }
                        tone={
                          brokerHasCapability(selectedSetup, "paper_trading")
                            ? "good"
                            : "warn"
                        }
                      />
                    </div>
                    <div className="broker-scope-block">
                      <span>Connection model</span>
                      <strong>{selectedSetup.tradingScope}</strong>
                    </div>
                    {selectedSetup.limitations.length > 0 && (
                      <div className="data-list wide">
                        {selectedSetup.limitations.map((limitation) => (
                          <span key={limitation}>{limitation}</span>
                        ))}
                      </div>
                    )}
                  </section>
                  <section className="broker-safety-copy">
                    <div className="broker-requirements">
                      <span>What you need</span>
                      <div>
                        {selectedSetup.requiredFields.map((field) => (
                          <strong key={field.key}>
                            {field.label}
                            {field.secret ? " (secret)" : ""}
                          </strong>
                        ))}
                      </div>
                    </div>
                    <ol className="setup-list">
                      {selectedSetup.setupSteps.map((step) => (
                        <li key={step}>{step}</li>
                      ))}
                    </ol>
                  </section>
                </div>
                <div className="action-row onboarding-step-actions">
                  <button
                    className="secondary-action"
                    onClick={restartProviderSelection}
                    type="button"
                  >
                    Change provider
                  </button>
                  <button
                    onClick={() => setActiveStep("credentials")}
                    type="button"
                  >
                    Continue to credentials
                  </button>
                </div>
              </div>
            )}
            {(activeStep === "credentials" || activeStep === "activate") && (
              <>
                <div className="broker-context-strip">
                  <div>
                    <span>Default account</span>
                    <strong>
                      {defaultCredential
                        ? getBrokerCredentialAccountLabel(defaultCredential)
                        : "Not set"}
                    </strong>
                  </div>
                  <div>
                    <span>Mapped routes</span>
                    <strong>{selectedCredentials.length}</strong>
                  </div>
                  <div>
                    <span>Account mapping</span>
                    <strong>
                      {brokerAccountModelCopy[selectedSetup.provider]}
                    </strong>
                  </div>
                  <div>
                    <span>Balance sync</span>
                    <strong>
                      {brokerHasCapability(selectedSetup, "portfolio_sync")
                        ? "Supported"
                        : "Not enabled"}
                    </strong>
                  </div>
                </div>
                {activeStep === "credentials" && (
                  <div className="overlay-step-panel">
                    <div className="onboarding-step-intro">
                      <strong>Step 3 - Store route credentials</strong>
                      <p className="body-copy">
                        Save the provider details first. Validation and balance
                        sync are unlocked from the saved routes table after the
                        route exists.
                      </p>
                    </div>
                    {selectedSetup.provider === "alpaca" && (
                      <AlpacaBrokerCredentialForm
                        onSaved={handleAlpacaSaved}
                        onSubmit={onConnectAlpaca}
                      />
                    )}
                    {selectedSetup.provider === "schwab" && (
                      <SchwabBrokerCredentialForm
                        onConnectDiscovered={onConnectDiscoveredSchwab}
                        onDiscoverAccounts={onDiscoverSchwabOAuth}
                        onSaved={() => setActiveStep("activate")}
                        onStartOAuth={onStartSchwabOAuth}
                      />
                    )}
                    {selectedSetup.provider === "robinhood" && (
                      <RobinhoodBrokerCredentialForm
                        onConnectDiscovered={onConnectDiscoveredRobinhood}
                        onDiscoverAccounts={onDiscoverRobinhoodCrypto}
                        onSaved={() => setActiveStep("activate")}
                        onSubmit={onConnectRobinhood}
                      />
                    )}
                  </div>
                )}
                {activeStep === "activate" && (
                  <div className="overlay-step-panel">
                    <div className="onboarding-step-intro">
                      <strong>Step 4 - Validate and sync the route</strong>
                      <p className="body-copy">
                        The route was saved. Validating it also syncs balances
                        when the provider supports it, so holdings and cash
                        appear in the portfolio views.
                      </p>
                    </div>
                    <div className="broker-activation-grid">
                      <div>
                        <span>1</span>
                        <strong>Validate route</strong>
                        <p>
                          Confirms the broker credentials and account mapping.
                        </p>
                      </div>
                      <div>
                        <span>2</span>
                        <strong>Sync balances</strong>
                        <p>Pulls holdings and cash into the portfolio views.</p>
                      </div>
                      <div>
                        <span>3</span>
                        <strong>Review readiness</strong>
                        <p>
                          Use the workflow checklist before previewing orders.
                        </p>
                      </div>
                    </div>
                    <div className="action-row onboarding-step-actions">
                      <button
                        className="secondary-action"
                        disabled={
                          !canRestartAccountOnboarding(
                            Boolean(savedCredential),
                            validationState,
                          )
                        }
                        onClick={restartProviderSelection}
                        type="button"
                      >
                        Add another route
                      </button>
                      {savedCredential &&
                      canCloseAccountOnboarding(validationState) ? (
                        <button onClick={onClose} type="button">
                          Close setup
                        </button>
                      ) : savedCredential ? (
                        <button
                          disabled={validationState.status === "pending"}
                          onClick={() => void validateAndClose()}
                          type="button"
                        >
                          {validationState.status === "pending"
                            ? "Validating route"
                            : validationState.status === "error"
                              ? "Retry validation"
                              : brokerHasCapability(
                                    selectedSetup,
                                    "portfolio_sync",
                                  )
                                ? "Validate and sync route"
                                : "Validate route"}
                        </button>
                      ) : (
                        <button onClick={onClose} type="button">
                          Close setup
                        </button>
                      )}
                    </div>
                    {isTabHidden && (
                      <p className="form-status tone-warn" role="status">
                        {accountOnboardingVisibilityMessage()}
                      </p>
                    )}
                    {validationState.message && (
                      <div
                        className={`form-status ${
                          validationState.status === "error"
                            ? "tone-danger"
                            : validationState.status === "success"
                              ? "tone-good"
                              : ""
                        }`}
                        role={
                          validationState.status === "error"
                            ? "alert"
                            : "status"
                        }
                      >
                        {validationState.message}
                      </div>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </section>
    </div>
  );
}

function AccountBalanceOverview({
  brokerCredentials,
  connectedAccounts,
}: {
  brokerCredentials: BrokerCredential[];
  connectedAccounts: ConnectedAccount[];
}) {
  const syncedEquity = connectedAccounts.reduce(
    (total, account) => total + account.equity,
    0,
  );
  const syncedCash = connectedAccounts.reduce(
    (total, account) => total + account.cash,
    0,
  );
  const syncedBuyingPower = connectedAccounts.reduce(
    (total, account) => total + account.buyingPower,
    0,
  );
  const linkedRouteCount = connectedAccounts.length + brokerCredentials.length;

  return (
    <div className="linked-balance-section">
      <div className="panel-heading">
        <div>
          <h3>Mapped Accounts</h3>
          <p className="body-copy">
            Saved routes and synced brokerage accounts appear here after the
            provider details are stored.
          </p>
        </div>
        <StatusChip
          label={`${linkedRouteCount} mapped`}
          tone={linkedRouteCount > 0 ? "good" : "neutral"}
        />
      </div>
      <div className="balance-summary-grid">
        <div>
          <span>Synced equity</span>
          <strong>{formatCurrency(syncedEquity)}</strong>
        </div>
        <div>
          <span>Synced cash</span>
          <strong>{formatCurrency(syncedCash)}</strong>
        </div>
        <div>
          <span>Buying power</span>
          <strong>{formatCurrency(syncedBuyingPower)}</strong>
        </div>
        <div>
          <span>Stored broker routes</span>
          <strong>{brokerCredentials.length}</strong>
        </div>
      </div>
      <div className="linked-balance-split">
        <div className="linked-balance-group">
          <div className="linked-balance-group-head">
            <div>
              <h4 className="broker-subsection-title">Synced accounts</h4>
              <p className="body-copy">
                Brokerage accounts with balances pulled from the provider.
              </p>
            </div>
            <StatusChip
              label={`${connectedAccounts.length} synced`}
              tone={connectedAccounts.length > 0 ? "good" : "neutral"}
            />
          </div>
          <div className="linked-balance-grid">
            {connectedAccounts.map((account) => (
              <section className="linked-balance-card synced" key={account.id}>
                <div className="balance-card-header">
                  <div>
                    <span>{account.provider}</span>
                    <strong>{account.nickname}</strong>
                  </div>
                  <StatusChip
                    label={account.freshness}
                    tone={account.freshness === "fresh" ? "good" : "warn"}
                  />
                </div>
                <div className="balance-card-values">
                  <div>
                    <span>Equity</span>
                    <strong>{formatCurrency(account.equity)}</strong>
                  </div>
                  <div>
                    <span>Cash</span>
                    <strong>{formatCurrency(account.cash)}</strong>
                  </div>
                  <div>
                    <span>Buying power</span>
                    <strong>{formatCurrency(account.buyingPower)}</strong>
                  </div>
                </div>
                <div className="balance-card-meta">
                  <span>{formatCredentialStatus(account.kind)}</span>
                  <span>{formatCredentialStatus(account.syncStatus)}</span>
                </div>
              </section>
            ))}
            {connectedAccounts.length === 0 && (
              <div className="linked-balance-empty">
                No accounts synced yet. Sync a stored route to pull balances.
              </div>
            )}
          </div>
        </div>
        <div className="linked-balance-group">
          <div className="linked-balance-group-head">
            <div>
              <h4 className="broker-subsection-title">
                Stored routes (pending sync)
              </h4>
              <p className="body-copy">
                Credentials saved in the vault. Balances stay hidden until the
                route is validated and synced.
              </p>
            </div>
            <StatusChip
              label={`${brokerCredentials.length} stored`}
              tone="neutral"
            />
          </div>
          <div className="linked-balance-grid">
            {brokerCredentials.map((credential) => {
              const canSync = brokerCredentialCanSync(credential);
              const syncPlaceholder = getBrokerSyncPlaceholder(credential);
              return (
                <section
                  className="linked-balance-card pending"
                  key={credential.id}
                >
                  <div className="balance-card-header">
                    <div>
                      <span>{getBrokerProviderLabel(credential.provider)}</span>
                      <strong>
                        {getBrokerCredentialAccountLabel(credential)}
                      </strong>
                    </div>
                    <StatusChip
                      label={formatCredentialStatus(credential.readinessStatus)}
                      tone={getCredentialStatusTone(credential)}
                    />
                  </div>
                  <div className="balance-card-values">
                    <div>
                      <span>Equity</span>
                      <strong>{syncPlaceholder}</strong>
                    </div>
                    <div>
                      <span>Cash</span>
                      <strong>{syncPlaceholder}</strong>
                    </div>
                    <div>
                      <span>Buying power</span>
                      <strong>{syncPlaceholder}</strong>
                    </div>
                  </div>
                  <div className="balance-card-meta">
                    <span>
                      {formatCredentialStatus(credential.environment)}
                    </span>
                    <span>
                      {credential.isDefault
                        ? "Default route"
                        : "Secondary route"}
                    </span>
                    <span>
                      Sync: {formatCredentialStatus(credential.syncStatus)}
                    </span>
                    <span>
                      Execution:{" "}
                      {formatCredentialStatus(credential.executionStatus)}
                    </span>
                  </div>
                  <p className="balance-card-note">
                    {credential.provider === "robinhood"
                      ? "Robinhood Crypto routing is stored, but automated crypto balance sync is not available yet."
                      : canSync
                        ? "Validate and sync this route to pull live balances here."
                        : "This provider route is stored, but balance sync is not enabled yet."}
                  </p>
                </section>
              );
            })}
            {brokerCredentials.length === 0 && (
              <div className="linked-balance-empty">
                No stored routes yet. Add a broker route to start balance sync.
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function OnboardingStepper({
  steps,
  activeStep,
  completedSteps,
}: {
  steps: { id: string; label: string }[];
  activeStep: string;
  completedSteps: Set<string>;
}) {
  return (
    <ol className="onboarding-stepper" aria-label="Onboarding steps">
      {steps.map((step, index) => {
        const isActive = step.id === activeStep;
        const isComplete = completedSteps.has(step.id);
        const state = isActive
          ? "active"
          : isComplete
            ? "complete"
            : "upcoming";
        return (
          <li
            aria-current={isActive ? "step" : undefined}
            className={`onboarding-step is-${state}`}
            key={step.id}
          >
            <span className="onboarding-step-index" aria-hidden="true">
              {isComplete && !isActive ? "✓" : index + 1}
            </span>
            <span className="onboarding-step-label">{step.label}</span>
          </li>
        );
      })}
    </ol>
  );
}

type FormStatusMessage = {
  tone: "good" | "warn" | "danger";
  message: string;
} | null;

function FormStatus({ status }: { status: FormStatusMessage }) {
  if (!status) {
    return null;
  }
  return (
    <div
      className={`form-status tone-${status.tone}`}
      role={status.tone === "danger" ? "alert" : "status"}
    >
      {status.message}
    </div>
  );
}

function AlpacaBrokerCredentialForm({
  onSaved,
  onSubmit,
}: {
  onSaved?: (credential: BrokerCredential) => void;
  onSubmit: (input: AlpacaBrokerCredentialInput) => Promise<BrokerCredential>;
}) {
  const [form, setForm] = useState<AlpacaBrokerCredentialInput>({
    environment: "paper",
    nickname: "Alpaca Paper",
    apiKey: "",
    apiSecret: "",
    isDefault: true,
  });
  const [status, setStatus] = useState<FormStatusMessage>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function submitForm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setIsSubmitting(true);
    setStatus(null);
    try {
      const credential = await onSubmit(form);
      setStatus({ tone: "good", message: "Credential saved." });
      setForm((current) => ({ ...current, apiKey: "", apiSecret: "" }));
      onSaved?.(credential);
    } catch (error) {
      setStatus({ tone: "danger", message: safeAccountOnboardingError(error) });
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <form
      className="credential-form"
      onSubmit={(event) => void submitForm(event)}
    >
      <div className="form-grid broker-form-grid">
        <label>
          <span>Nickname</span>
          <input
            onChange={(event) =>
              setForm((current) => ({
                ...current,
                nickname: event.target.value,
              }))
            }
            required
            value={form.nickname}
          />
        </label>
        <label>
          <span>Environment</span>
          <select
            onChange={(event) =>
              setForm((current) => ({
                ...current,
                environment: event.target.value as "paper" | "live",
              }))
            }
            value={form.environment}
          >
            <option value="paper">paper</option>
            <option value="live">live</option>
          </select>
        </label>
        <label>
          <span>API key</span>
          <input
            autoComplete="off"
            onChange={(event) =>
              setForm((current) => ({ ...current, apiKey: event.target.value }))
            }
            required
            type="password"
            value={form.apiKey}
          />
        </label>
        <label>
          <span>API secret</span>
          <input
            autoComplete="off"
            onChange={(event) =>
              setForm((current) => ({
                ...current,
                apiSecret: event.target.value,
              }))
            }
            required
            type="password"
            value={form.apiSecret}
          />
        </label>
      </div>
      <label className="checkbox-row">
        <input
          checked={form.isDefault}
          onChange={(event) =>
            setForm((current) => ({
              ...current,
              isDefault: event.target.checked,
            }))
          }
          type="checkbox"
        />
        <span>Default for this provider</span>
      </label>
      <div className="action-row">
        <button disabled={isSubmitting} type="submit">
          {isSubmitting ? "Saving" : "Store Alpaca details"}
        </button>
      </div>
      <FormStatus status={status} />
    </form>
  );
}

function duplicateSchwabAccountHashes(
  accounts: Pick<SchwabDiscoveredAccountSelection, "accountHash">[],
) {
  const seen = new Set<string>();
  const duplicateHashes = new Set<string>();
  accounts.forEach((account) => {
    if (seen.has(account.accountHash)) {
      duplicateHashes.add(account.accountHash);
      return;
    }
    seen.add(account.accountHash);
  });
  return Array.from(duplicateHashes);
}

function formatSchwabAccountHash(accountHash: string) {
  return accountHash.length > 16
    ? `${accountHash.slice(0, 8)}...${accountHash.slice(-4)}`
    : accountHash;
}

function formatSchwabAccountIdentifier(
  account: SchwabDiscoveredAccountSelection,
) {
  return account.accountNumberLast4
    ? `****${account.accountNumberLast4} / ${formatSchwabAccountHash(
        account.accountHash,
      )}`
    : formatSchwabAccountHash(account.accountHash);
}

function SchwabBrokerCredentialForm({
  onConnectDiscovered,
  onDiscoverAccounts,
  onSaved,
  onStartOAuth,
}: {
  onConnectDiscovered: (
    input: SchwabOAuthConnectDiscoveredInput,
  ) => Promise<void>;
  onDiscoverAccounts: (
    input: SchwabOAuthDiscoveryInput,
  ) => Promise<SchwabOAuthAccountDiscoveryResponse>;
  onSaved?: () => void;
  onStartOAuth: (
    input: SchwabOAuthStartInput,
  ) => Promise<SchwabOAuthStartResponse>;
}) {
  const [form, setForm] = useState({
    nickname: "Charles Schwab",
    appKey: "",
    appSecret: "",
    redirectUri: "",
    code: "",
    state: "",
  });
  const [authorizationUrl, setAuthorizationUrl] = useState("");
  const [discovery, setDiscovery] =
    useState<SchwabOAuthAccountDiscoveryResponse | null>(null);
  const [accountSelections, setAccountSelections] = useState<
    SchwabDiscoveredAccountSelection[]
  >([]);
  const [defaultAccountHash, setDefaultAccountHash] = useState("");
  const [status, setStatus] = useState<FormStatusMessage>(null);
  const [isStarting, setIsStarting] = useState(false);
  const [isDiscovering, setIsDiscovering] = useState(false);
  const [isConnecting, setIsConnecting] = useState(false);
  const [activeStep, setActiveStep] = useState<
    "credentials" | "authorize" | "accounts"
  >("credentials");

  useEffect(() => {
    if (discovery) {
      setActiveStep("accounts");
    }
  }, [discovery]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const returnedCode = params.get("code");
    const returnedState = params.get("state");
    const savedRaw = window.sessionStorage.getItem("stakes:schwab-oauth");
    type SavedSchwabOAuthSession = {
      appKey?: string;
      redirectUri?: string;
      state?: string;
    };
    let saved: SavedSchwabOAuthSession | null = null;
    if (savedRaw) {
      try {
        saved = JSON.parse(savedRaw) as SavedSchwabOAuthSession;
      } catch {
        saved = null;
      }
    }
    setForm((current) => ({
      ...current,
      appKey: current.appKey || saved?.appKey || "",
      redirectUri: current.redirectUri || saved?.redirectUri || "",
      state: current.state || returnedState || saved?.state || "",
      code: current.code || returnedCode || "",
    }));
  }, []);

  async function startOAuth() {
    if (!form.appKey.trim() || !form.redirectUri.trim()) {
      setStatus({
        tone: "danger",
        message: "App key and callback URL are required.",
      });
      return;
    }
    setIsStarting(true);
    setStatus(null);
    try {
      const response = await onStartOAuth({
        appKey: form.appKey.trim(),
        redirectUri: form.redirectUri.trim(),
      });
      setAuthorizationUrl(response.authorizationUrl);
      setForm((current) => ({ ...current, state: response.state }));
      if (typeof window !== "undefined") {
        window.sessionStorage.setItem(
          "stakes:schwab-oauth",
          JSON.stringify({
            appKey: form.appKey.trim(),
            redirectUri: form.redirectUri.trim(),
            state: response.state,
          }),
        );
        window.open(response.authorizationUrl, "_blank", "noopener,noreferrer");
      }
      setStatus({ tone: "good", message: "Schwab authorization opened." });
    } catch (error) {
      setStatus({
        tone: "danger",
        message:
          error instanceof Error ? error.message : "Unable to start OAuth.",
      });
    } finally {
      setIsStarting(false);
    }
  }

  async function discoverAccounts(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setIsDiscovering(true);
    setStatus(null);
    try {
      const response = await onDiscoverAccounts({
        appKey: form.appKey.trim(),
        appSecret: form.appSecret,
        code: form.code.trim(),
        redirectUri: form.redirectUri.trim(),
        state: form.state.trim(),
      });
      setDiscovery(response);
      setAccountSelections(
        response.accounts.map((account) => ({
          ...account,
          selected: true,
          nickname: account.displayName,
        })),
      );
      setDefaultAccountHash("");
      const duplicateHashes = duplicateSchwabAccountHashes(
        response.accounts.map((account) => ({
          ...account,
          selected: true,
          nickname: account.displayName,
        })),
      );
      setStatus(
        duplicateHashes.length > 0
          ? {
              tone: "danger",
              message:
                "Duplicate Schwab account hashes were returned. Restart OAuth before saving.",
            }
          : {
              tone: "good",
              message: `${response.accounts.length} Schwab account routes found.`,
            },
      );
    } catch (error) {
      setStatus({
        tone: "danger",
        message:
          error instanceof Error
            ? error.message
            : "Unable to discover accounts.",
      });
    } finally {
      setIsDiscovering(false);
    }
  }

  async function connectSelectedAccounts() {
    if (!discovery) return;
    const selectedAccounts = accountSelections.filter(
      (account) => account.selected,
    );
    if (selectedAccounts.length === 0) {
      setStatus({
        tone: "danger",
        message: "Select at least one Schwab account.",
      });
      return;
    }
    const duplicateHashes = duplicateSchwabAccountHashes(selectedAccounts);
    if (duplicateHashes.length > 0) {
      setStatus({
        tone: "danger",
        message: "Duplicate Schwab account hashes cannot be saved.",
      });
      return;
    }
    const defaultIsSelected = selectedAccounts.some(
      (account) => account.accountHash === defaultAccountHash,
    );
    if (!defaultAccountHash || !defaultIsSelected) {
      setStatus({
        tone: "danger",
        message: "Choose one selected Schwab account as the default route.",
      });
      return;
    }
    setIsConnecting(true);
    setStatus(null);
    try {
      await onConnectDiscovered({
        nickname: form.nickname.trim() || "Charles Schwab",
        oauthExchangeToken: discovery.oauthExchangeToken,
        accounts: selectedAccounts.map((account) => ({
          accountHash: account.accountHash,
          nickname: account.nickname.trim() || undefined,
        })),
        defaultAccountHash,
      });
      setStatus({
        tone: "good",
        message: "Schwab accounts saved for validation.",
      });
      setForm((current) => ({
        ...current,
        appSecret: "",
        code: "",
        state: "",
      }));
      setAuthorizationUrl("");
      setDiscovery(null);
      setAccountSelections([]);
      setDefaultAccountHash("");
      if (typeof window !== "undefined") {
        window.sessionStorage.removeItem("stakes:schwab-oauth");
      }
      onSaved?.();
    } catch (error) {
      setStatus({
        tone: "danger",
        message:
          error instanceof Error
            ? error.message
            : "Unable to connect accounts.",
      });
    } finally {
      setIsConnecting(false);
    }
  }

  function updateAccountNickname(accountHash: string, nickname: string) {
    setAccountSelections((current) =>
      current.map((account) =>
        account.accountHash === accountHash
          ? { ...account, nickname }
          : account,
      ),
    );
  }

  function updateAccountSelected(accountHash: string, selected: boolean) {
    const nextAccounts = accountSelections.map((account) =>
      account.accountHash === accountHash ? { ...account, selected } : account,
    );
    setAccountSelections(nextAccounts);
    if (!selected && defaultAccountHash === accountHash) {
      setDefaultAccountHash("");
    }
  }

  const selectedAccounts = accountSelections.filter(
    (account) => account.selected,
  );
  const duplicateAccountHashes = duplicateSchwabAccountHashes(selectedAccounts);
  const defaultIsSelected = selectedAccounts.some(
    (account) => account.accountHash === defaultAccountHash,
  );
  const canConnectSelectedAccounts =
    selectedAccounts.length > 0 &&
    defaultIsSelected &&
    duplicateAccountHashes.length === 0 &&
    !isConnecting;

  const credentialsComplete =
    Boolean(form.appKey.trim()) &&
    Boolean(form.appSecret.trim()) &&
    Boolean(form.redirectUri.trim());
  const authorizeComplete =
    Boolean(form.code.trim()) && Boolean(form.state.trim());
  const completedSteps = new Set<string>();
  if (credentialsComplete) {
    completedSteps.add("credentials");
  }
  if (authorizeComplete) {
    completedSteps.add("authorize");
  }
  if (discovery) {
    completedSteps.add("accounts");
  }

  return (
    <form
      className="credential-form onboarding-form"
      onSubmit={(event) => void discoverAccounts(event)}
    >
      <OnboardingStepper
        activeStep={activeStep}
        completedSteps={completedSteps}
        steps={[
          { id: "credentials", label: "App credentials" },
          { id: "authorize", label: "Authorize" },
          { id: "accounts", label: "Select accounts" },
        ]}
      />

      {activeStep === "credentials" && (
        <div className="onboarding-step-panel">
          <div className="onboarding-step-intro">
            <strong>Step 1 — Enter your Schwab app credentials</strong>
            <p className="body-copy">
              These come from your Individual Trader API app in the Schwab
              Developer Portal. The callback URL must match the one registered
              there.
            </p>
          </div>
          <div className="form-grid broker-form-grid">
            <label>
              <span>Route nickname</span>
              <input
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    nickname: event.target.value,
                  }))
                }
                required
                value={form.nickname}
              />
            </label>
            <label>
              <span>Callback URL</span>
              <input
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    redirectUri: event.target.value,
                  }))
                }
                required
                value={form.redirectUri}
              />
            </label>
            <label>
              <span>App key</span>
              <input
                autoComplete="off"
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    appKey: event.target.value,
                  }))
                }
                required
                type="password"
                value={form.appKey}
              />
            </label>
            <label>
              <span>App secret</span>
              <input
                autoComplete="off"
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    appSecret: event.target.value,
                  }))
                }
                required
                type="password"
                value={form.appSecret}
              />
            </label>
          </div>
          <div className="action-row onboarding-step-actions">
            <button
              disabled={!credentialsComplete}
              onClick={() => setActiveStep("authorize")}
              type="button"
            >
              Next: Authorize
            </button>
          </div>
        </div>
      )}

      {activeStep === "authorize" && (
        <div className="onboarding-step-panel">
          <div className="onboarding-step-intro">
            <strong>Step 2 — Authorize with Schwab</strong>
            <p className="body-copy">
              Open the Schwab consent screen, sign in, and paste the returned
              authorization code and state back here.
            </p>
          </div>
          <div className="action-row">
            <button
              disabled={isStarting}
              onClick={() => void startOAuth()}
              type="button"
            >
              {isStarting ? "Opening" : "Open Schwab OAuth"}
            </button>
          </div>
          {authorizationUrl && (
            <a
              className="oauth-link"
              href={authorizationUrl}
              rel="noreferrer"
              target="_blank"
            >
              Open authorization URL
            </a>
          )}
          <div className="form-grid broker-form-grid">
            <label>
              <span>Authorization code</span>
              <input
                autoComplete="off"
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    code: event.target.value,
                  }))
                }
                required
                type="password"
                value={form.code}
              />
            </label>
            <label>
              <span>Returned state</span>
              <input
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    state: event.target.value,
                  }))
                }
                required
                value={form.state}
              />
            </label>
          </div>
          <div className="action-row onboarding-step-actions">
            <button
              className="secondary-action"
              onClick={() => setActiveStep("credentials")}
              type="button"
            >
              Back
            </button>
            <button
              disabled={isDiscovering || !authorizeComplete}
              type="submit"
            >
              {isDiscovering ? "Discovering" : "Discover accounts"}
            </button>
          </div>
        </div>
      )}

      {activeStep === "accounts" && (
        <div className="onboarding-step-panel">
          <div className="onboarding-step-intro">
            <strong>Step 3 — Select accounts to store</strong>
            <p className="body-copy">
              Choose the tradable account routes to save and pick one default.
            </p>
          </div>
          {discovery ? (
            <div className="schwab-account-selection">
              <div className="schwab-selection-summary">
                <StatusChip
                  label={`${selectedAccounts.length} selected`}
                  tone={selectedAccounts.length > 0 ? "good" : "warn"}
                />
                <StatusChip
                  label={defaultIsSelected ? "Default set" : "Default required"}
                  tone={defaultIsSelected ? "good" : "warn"}
                />
                {duplicateAccountHashes.length > 0 && (
                  <StatusChip label="Duplicate account" tone="danger" />
                )}
              </div>
              {!canConnectSelectedAccounts && (
                <p className="inline-warning" role="alert">
                  {selectedAccounts.length === 0
                    ? "Select at least one account to store."
                    : duplicateAccountHashes.length > 0
                      ? "Two selected accounts share the same account hash. Deselect the duplicate before continuing."
                      : "Choose which selected account should be the default route."}
                </p>
              )}
              <div className="schwab-account-selection-list">
                {accountSelections.map((account) => (
                  <div
                    className="schwab-account-selection-row"
                    key={account.accountHash}
                  >
                    <span className="schwab-selection-control">
                      <input
                        checked={account.selected}
                        onChange={(event) =>
                          updateAccountSelected(
                            account.accountHash,
                            event.target.checked,
                          )
                        }
                        title={`Select ${account.displayName}`}
                        type="checkbox"
                      />
                    </span>
                    <span className="schwab-account-label">
                      <strong>{account.displayName}</strong>
                      <small>{formatSchwabAccountIdentifier(account)}</small>
                    </span>
                    <label>
                      <span>Nickname</span>
                      <input
                        onChange={(event) =>
                          updateAccountNickname(
                            account.accountHash,
                            event.target.value,
                          )
                        }
                        value={account.nickname}
                      />
                    </label>
                    <label className="schwab-default-choice">
                      <input
                        checked={defaultAccountHash === account.accountHash}
                        disabled={!account.selected}
                        name="schwab-default-account"
                        onChange={() =>
                          setDefaultAccountHash(account.accountHash)
                        }
                        type="radio"
                      />
                      <span>Default</span>
                    </label>
                  </div>
                ))}
              </div>
              <div className="action-row onboarding-step-actions">
                <button
                  className="secondary-action"
                  onClick={() => setActiveStep("authorize")}
                  type="button"
                >
                  Back
                </button>
                <button
                  disabled={!canConnectSelectedAccounts}
                  onClick={() => void connectSelectedAccounts()}
                  type="button"
                >
                  {isConnecting ? "Saving" : "Store selected accounts"}
                </button>
              </div>
            </div>
          ) : (
            <p className="body-copy">
              Discover accounts in the previous step to choose routes here.
            </p>
          )}
        </div>
      )}
      <FormStatus status={status} />
    </form>
  );
}

function duplicateRobinhoodAccountNumbers(
  accounts: Pick<RobinhoodCryptoAccountSelection, "accountNumber">[],
) {
  const seen = new Set<string>();
  const duplicateAccountNumbers = new Set<string>();
  accounts.forEach((account) => {
    if (seen.has(account.accountNumber)) {
      duplicateAccountNumbers.add(account.accountNumber);
      return;
    }
    seen.add(account.accountNumber);
  });
  return Array.from(duplicateAccountNumbers);
}

function formatRobinhoodAccountNumber(accountNumber: string) {
  return accountNumber.length > 16
    ? `${accountNumber.slice(0, 8)}...${accountNumber.slice(-4)}`
    : accountNumber;
}

function formatRobinhoodAccountIdentifier(
  account: RobinhoodCryptoAccountSelection,
) {
  return account.accountNumberLast4
    ? `****${account.accountNumberLast4} / ${formatRobinhoodAccountNumber(
        account.accountNumber,
      )}`
    : formatRobinhoodAccountNumber(account.accountNumber);
}

function formatRobinhoodAccountStatus(
  account: RobinhoodCryptoAccountSelection,
) {
  const buyingPower =
    account.buyingPower && account.buyingPowerCurrency
      ? `${account.buyingPower} ${account.buyingPowerCurrency}`
      : account.buyingPower;
  return buyingPower ? `${account.status} / ${buyingPower}` : account.status;
}

function RobinhoodBrokerCredentialForm({
  onConnectDiscovered,
  onDiscoverAccounts,
  onSaved,
  onSubmit,
}: {
  onConnectDiscovered: (
    input: RobinhoodCryptoConnectDiscoveredInput,
  ) => Promise<void>;
  onDiscoverAccounts: (
    input: RobinhoodCryptoDiscoveryInput,
  ) => Promise<RobinhoodCryptoAccountDiscoveryResponse>;
  onSaved?: () => void;
  onSubmit: (input: RobinhoodBrokerCredentialInput) => Promise<void>;
}) {
  const [form, setForm] = useState<RobinhoodBrokerCredentialInput>({
    nickname: "Robinhood Crypto",
    apiKey: "",
    base64PrivateKey: "",
    accountNumber: "",
    isDefault: true,
  });
  const [discovery, setDiscovery] =
    useState<RobinhoodCryptoAccountDiscoveryResponse | null>(null);
  const [accountSelections, setAccountSelections] = useState<
    RobinhoodCryptoAccountSelection[]
  >([]);
  const [defaultAccountNumber, setDefaultAccountNumber] = useState("");
  const [status, setStatus] = useState<FormStatusMessage>(null);
  const [isDiscovering, setIsDiscovering] = useState(false);
  const [isConnecting, setIsConnecting] = useState(false);
  const [isSubmittingManual, setIsSubmittingManual] = useState(false);
  const [activeStep, setActiveStep] = useState<"credentials" | "accounts">(
    "credentials",
  );

  async function discoverAccounts(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form.apiKey.trim() || !form.base64PrivateKey.trim()) {
      setStatus({
        tone: "danger",
        message: "API key and private key are required.",
      });
      return;
    }
    setIsDiscovering(true);
    setStatus(null);
    try {
      const response = await onDiscoverAccounts({
        apiKey: form.apiKey.trim(),
        base64PrivateKey: form.base64PrivateKey,
      });
      const nextSelections = response.accounts.map((account) => ({
        ...account,
        selected: true,
        nickname: account.displayName,
      }));
      setDiscovery(response);
      setAccountSelections(nextSelections);
      setDefaultAccountNumber(nextSelections[0]?.accountNumber ?? "");
      const duplicateAccountNumbers =
        duplicateRobinhoodAccountNumbers(nextSelections);
      setActiveStep("accounts");
      setStatus(
        duplicateAccountNumbers.length > 0
          ? {
              tone: "danger",
              message:
                "Duplicate Robinhood account numbers were returned. Refresh discovery before saving.",
            }
          : {
              tone: "good",
              message: `${response.accounts.length} Robinhood account routes found.`,
            },
      );
    } catch (error) {
      setStatus({
        tone: "danger",
        message:
          error instanceof Error
            ? error.message
            : "Unable to discover accounts.",
      });
    } finally {
      setIsDiscovering(false);
    }
  }

  async function connectSelectedAccounts() {
    if (!discovery) return;
    const selectedAccounts = accountSelections.filter(
      (account) => account.selected,
    );
    if (selectedAccounts.length === 0) {
      setStatus({
        tone: "danger",
        message: "Select at least one Robinhood account.",
      });
      return;
    }
    const duplicateAccountNumbers =
      duplicateRobinhoodAccountNumbers(selectedAccounts);
    if (duplicateAccountNumbers.length > 0) {
      setStatus({
        tone: "danger",
        message: "Duplicate Robinhood account numbers cannot be saved.",
      });
      return;
    }
    const defaultIsSelected = selectedAccounts.some(
      (account) => account.accountNumber === defaultAccountNumber,
    );
    if (!defaultAccountNumber || !defaultIsSelected) {
      setStatus({
        tone: "danger",
        message: "Choose one selected Robinhood account as the default route.",
      });
      return;
    }
    setIsConnecting(true);
    setStatus(null);
    try {
      await onConnectDiscovered({
        nickname: form.nickname.trim() || "Robinhood Crypto",
        apiKey: form.apiKey.trim(),
        base64PrivateKey: form.base64PrivateKey,
        accounts: selectedAccounts.map((account) => ({
          accountNumber: account.accountNumber,
          nickname: account.nickname.trim() || undefined,
        })),
        defaultAccountNumber,
      });
      setStatus({
        tone: "good",
        message: "Robinhood accounts saved for validation.",
      });
      setForm((current) => ({
        ...current,
        apiKey: "",
        base64PrivateKey: "",
        accountNumber: "",
      }));
      setDiscovery(null);
      setAccountSelections([]);
      setDefaultAccountNumber("");
      setActiveStep("credentials");
      onSaved?.();
    } catch (error) {
      setStatus({
        tone: "danger",
        message:
          error instanceof Error
            ? error.message
            : "Unable to connect accounts.",
      });
    } finally {
      setIsConnecting(false);
    }
  }

  async function submitManualRoute() {
    if (!form.apiKey.trim() || !form.base64PrivateKey.trim()) {
      setStatus({
        tone: "danger",
        message: "API key and private key are required.",
      });
      return;
    }
    if (!form.accountNumber.trim()) {
      setStatus({
        tone: "danger",
        message: "Enter a Robinhood account number or discover accounts.",
      });
      return;
    }
    setIsSubmittingManual(true);
    setStatus(null);
    try {
      await onSubmit({
        ...form,
        nickname: form.nickname.trim() || "Robinhood Crypto",
        apiKey: form.apiKey.trim(),
        accountNumber: form.accountNumber.trim(),
      });
      setStatus({
        tone: "good",
        message: "Robinhood route saved for validation.",
      });
      setForm((current) => ({
        ...current,
        apiKey: "",
        base64PrivateKey: "",
        accountNumber: "",
      }));
      setDiscovery(null);
      setAccountSelections([]);
      setDefaultAccountNumber("");
      setActiveStep("credentials");
      onSaved?.();
    } catch (error) {
      setStatus({
        tone: "danger",
        message: error instanceof Error ? error.message : "Unable to save.",
      });
    } finally {
      setIsSubmittingManual(false);
    }
  }

  function updateAccountNickname(accountNumber: string, nickname: string) {
    setAccountSelections((current) =>
      current.map((account) =>
        account.accountNumber === accountNumber
          ? { ...account, nickname }
          : account,
      ),
    );
  }

  function updateAccountSelected(accountNumber: string, selected: boolean) {
    const nextAccounts = accountSelections.map((account) =>
      account.accountNumber === accountNumber
        ? { ...account, selected }
        : account,
    );
    setAccountSelections(nextAccounts);
    if (!selected && defaultAccountNumber === accountNumber) {
      setDefaultAccountNumber("");
    }
  }

  const selectedAccounts = accountSelections.filter(
    (account) => account.selected,
  );
  const duplicateAccountNumbers =
    duplicateRobinhoodAccountNumbers(selectedAccounts);
  const defaultIsSelected = selectedAccounts.some(
    (account) => account.accountNumber === defaultAccountNumber,
  );
  const canConnectSelectedAccounts =
    selectedAccounts.length > 0 &&
    defaultIsSelected &&
    duplicateAccountNumbers.length === 0 &&
    Boolean(form.apiKey.trim()) &&
    Boolean(form.base64PrivateKey.trim()) &&
    !isConnecting;

  const credentialsComplete =
    Boolean(form.apiKey.trim()) && Boolean(form.base64PrivateKey.trim());
  const completedSteps = new Set<string>();
  if (credentialsComplete) {
    completedSteps.add("credentials");
  }
  if (discovery) {
    completedSteps.add("accounts");
  }

  return (
    <form
      className="credential-form onboarding-form"
      onSubmit={(event) => void discoverAccounts(event)}
    >
      <OnboardingStepper
        activeStep={activeStep}
        completedSteps={completedSteps}
        steps={[
          { id: "credentials", label: "API credentials" },
          { id: "accounts", label: "Select accounts" },
        ]}
      />

      {activeStep === "credentials" && (
        <div className="onboarding-step-panel">
          <div className="onboarding-step-intro">
            <strong>Step 1 — Enter your Robinhood Crypto API keys</strong>
            <p className="body-copy">
              Generate an API key and base64 private key in Robinhood. You can
              discover accounts automatically, or store a single route manually
              with a known account number.
            </p>
          </div>
          <div className="form-grid broker-form-grid">
            <label>
              <span>Route nickname</span>
              <input
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    nickname: event.target.value,
                  }))
                }
                required
                value={form.nickname}
              />
            </label>
            <label>
              <span>Manual account number</span>
              <input
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    accountNumber: event.target.value,
                  }))
                }
                value={form.accountNumber}
              />
            </label>
            <label>
              <span>API key</span>
              <input
                autoComplete="off"
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    apiKey: event.target.value,
                  }))
                }
                required
                type="password"
                value={form.apiKey}
              />
            </label>
            <label>
              <span>Base64 private key</span>
              <input
                autoComplete="off"
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    base64PrivateKey: event.target.value,
                  }))
                }
                required
                type="password"
                value={form.base64PrivateKey}
              />
            </label>
          </div>
          <label className="checkbox-row">
            <input
              checked={form.isDefault}
              onChange={(event) =>
                setForm((current) => ({
                  ...current,
                  isDefault: event.target.checked,
                }))
              }
              type="checkbox"
            />
            <span>Default for manual Robinhood route</span>
          </label>
          <div className="action-row onboarding-step-actions">
            <button
              disabled={isDiscovering || !credentialsComplete}
              type="submit"
            >
              {isDiscovering ? "Discovering" : "Next: Discover accounts"}
            </button>
            <button
              className="secondary-action"
              disabled={
                isSubmittingManual ||
                !credentialsComplete ||
                !form.accountNumber.trim()
              }
              onClick={() => void submitManualRoute()}
              type="button"
            >
              {isSubmittingManual ? "Saving" : "Store manual route"}
            </button>
          </div>
        </div>
      )}

      {activeStep === "accounts" && (
        <div className="onboarding-step-panel">
          <div className="onboarding-step-intro">
            <strong>Step 2 — Select accounts to store</strong>
            <p className="body-copy">
              Choose the discovered Robinhood routes to save and pick one
              default.
            </p>
          </div>
          {discovery ? (
            <div className="schwab-account-selection">
              <div className="schwab-selection-summary">
                <StatusChip
                  label={`${selectedAccounts.length} selected`}
                  tone={selectedAccounts.length > 0 ? "good" : "warn"}
                />
                <StatusChip
                  label={defaultIsSelected ? "Default set" : "Default required"}
                  tone={defaultIsSelected ? "good" : "warn"}
                />
                {duplicateAccountNumbers.length > 0 && (
                  <StatusChip label="Duplicate account" tone="danger" />
                )}
              </div>
              {!canConnectSelectedAccounts && (
                <p className="inline-warning" role="alert">
                  {selectedAccounts.length === 0
                    ? "Select at least one account to store."
                    : duplicateAccountNumbers.length > 0
                      ? "Two selected accounts share the same account number. Deselect the duplicate before continuing."
                      : "Choose which selected account should be the default route."}
                </p>
              )}
              <div className="schwab-account-selection-list">
                {accountSelections.map((account) => (
                  <div
                    className="schwab-account-selection-row"
                    key={account.accountNumber}
                  >
                    <span className="schwab-selection-control">
                      <input
                        checked={account.selected}
                        onChange={(event) =>
                          updateAccountSelected(
                            account.accountNumber,
                            event.target.checked,
                          )
                        }
                        title={`Select ${account.displayName}`}
                        type="checkbox"
                      />
                    </span>
                    <span className="schwab-account-label">
                      <strong>{account.displayName}</strong>
                      <small>{formatRobinhoodAccountIdentifier(account)}</small>
                      <small>{formatRobinhoodAccountStatus(account)}</small>
                    </span>
                    <label>
                      <span>Nickname</span>
                      <input
                        onChange={(event) =>
                          updateAccountNickname(
                            account.accountNumber,
                            event.target.value,
                          )
                        }
                        value={account.nickname}
                      />
                    </label>
                    <label className="schwab-default-choice">
                      <input
                        checked={defaultAccountNumber === account.accountNumber}
                        disabled={!account.selected}
                        name="robinhood-default-account"
                        onChange={() =>
                          setDefaultAccountNumber(account.accountNumber)
                        }
                        type="radio"
                      />
                      <span>Default</span>
                    </label>
                  </div>
                ))}
              </div>
              <div className="action-row onboarding-step-actions">
                <button
                  className="secondary-action"
                  onClick={() => setActiveStep("credentials")}
                  type="button"
                >
                  Back
                </button>
                <button
                  disabled={!canConnectSelectedAccounts}
                  onClick={() => void connectSelectedAccounts()}
                  type="button"
                >
                  {isConnecting ? "Saving" : "Store selected accounts"}
                </button>
              </div>
            </div>
          ) : (
            <p className="body-copy">
              Discover accounts in the previous step to choose routes here.
            </p>
          )}
        </div>
      )}
      <FormStatus status={status} />
    </form>
  );
}

function AiFoundryScreen({
  account,
  profile,
}: {
  account?: PlatformAccountView;
  profile: UserProfile;
}) {
  return (
    <div className="stack">
      <section className="surface">
        <h3>Strategy Prompt</h3>
        <div className="prompt-box">
          Proposal generation is unavailable. Use the strategy builder to create
          a manual draft.
        </div>
        <div className="action-row">
          <button type="button" disabled>
            Generate proposal
          </button>
        </div>
        <p className="body-copy">
          Strategy proposal generation is not configured.
        </p>
      </section>
      <div className="two-column">
        <section className="surface">
          <h3>Generated Proposal</h3>
          <p className="body-copy">
            No proposal has been generated for{" "}
            {account?.name ?? "selected account"} by {profile.displayName}.
          </p>
        </section>
        <section className="surface">
          <h3>Risk Memo</h3>
          <p className="body-copy">
            A risk memo will be available when proposal generation is
            configured.
          </p>
        </section>
      </div>
    </div>
  );
}

function StrategyRegistryScreen({
  connectedAccount,
  onCreateSingleStockStrategy,
  onCreateTwoStockStrategy,
  onNavigate,
  onUpdateStrategyPolicy,
  onUpdateStrategyDraft,
  onUpdateStrategyLifecycle,
  policies,
  strategies,
}: {
  connectedAccount?: ConnectedAccount;
  onCreateSingleStockStrategy: (input: SingleStockBuilderInput) => void;
  onCreateTwoStockStrategy: (input: TwoStockBuilderInput) => void;
  onNavigate: (screen: ScreenId) => void;
  onUpdateStrategyPolicy: (
    strategyId: string,
    request: StrategyPolicyRevisionRequest,
  ) => Promise<boolean>;
  onUpdateStrategyDraft: (
    strategyId: string,
    accountId: string,
    request: UpdateStrategyDraftRequest,
  ) => Promise<void>;
  onUpdateStrategyLifecycle: (
    strategyId: string,
    lifecycle: StrategyLifecycleStatus,
  ) => Promise<boolean>;
  policies: StrategyPolicy[];
  strategies: Strategy[];
}) {
  const [singleBuilder, setSingleBuilder] = useState({
    name: "AAPL vs Cash Momentum",
    symbol: "AAPL",
    source: "MANUAL" as Strategy["source"],
    cashBufferPct: "5",
    maxStockAllocationPct: "95",
    entryMovingAverageDays: "50",
    exitMovingAverageDays: "50",
    rebalanceDriftThresholdPct: "5",
    thesis: "Hold the core position while the trend remains intact.",
    cadence: "long_term" as const,
    reviewDate: "2026-12-31",
    targetUnit: "price" as const,
    targetRangeMin: "180",
    targetRangeMax: "220",
    sentimentTriggers: "thesis_invalidated",
    conditionTriggers: "price_below_exit_average",
    positionSizePct: "10",
    exitPlan: "price_below_moving_average",
  });
  const [twoBuilder, setTwoBuilder] = useState({
    name: "AAPL MSFT Relative Strength",
    primarySymbol: "AAPL",
    secondarySymbol: "MSFT",
    source: "MANUAL" as Strategy["source"],
    cashBufferPct: "5",
    primaryStockAllocationPct: "50",
    secondaryStockAllocationPct: "45",
    targetCashAllocationPct: "5",
    relativeStrengthLookbackDays: "63",
    cashDefenseMovingAverageDays: "100",
    rebalanceDriftThresholdPct: "5",
    thesis:
      "Rotate between the stronger stock while cash defense remains intact.",
    cadence: "weekly" as const,
    reviewDate: "2026-12-31",
    targetUnit: "price" as const,
    targetRangeMin: "180",
    targetRangeMax: "220",
    sentimentTriggers: "relative_strength_invalidated",
    conditionTriggers: "cash_defense_triggered",
    exitPlan: "cash_defense_price_below_moving_average",
  });
  const [singleBuilderError, setSingleBuilderError] = useState("");
  const [twoBuilderError, setTwoBuilderError] = useState("");
  const [selectedStrategyId, setSelectedStrategyId] = useState<string | null>(
    strategies[0]?.strategyId ?? null,
  );
  const [editingStrategyId, setEditingStrategyId] = useState<string | null>(
    null,
  );
  const [editingDraftId, setEditingDraftId] = useState<string | null>(null);
  const [draftUpdateMessage, setDraftUpdateMessage] = useState("");
  const [deleteConfirmationId, setDeleteConfirmationId] = useState<
    string | null
  >(null);
  const [isSavingPolicy, setIsSavingPolicy] = useState(false);
  const [isDeletingStrategy, setIsDeletingStrategy] = useState(false);
  const [policyEditorError, setPolicyEditorError] = useState("");
  const [policyEditor, setPolicyEditor] = useState({
    targetUnit: "price" as "price" | "portfolio_value",
    targetMode: "range" as "range" | "value" | "none",
    targetValue: "",
    targetRangeMin: "",
    targetRangeMax: "",
    ruleDays: "",
    exitPlan: "",
    reason: "",
  });
  const selectedStrategy =
    strategies.find((strategy) => strategy.strategyId === selectedStrategyId) ??
    strategies[0];
  const selectedPolicy = selectedStrategy
    ? policies.find(
        (policy) => policy.strategyId === selectedStrategy.strategyId,
      )
    : undefined;
  const selectedDecision = selectedStrategy
    ? buildDecisionSummary(selectedStrategy, connectedAccount)
    : undefined;
  const nextLifecycle: StrategyLifecycleStatus | null = selectedPolicy
    ? selectedPolicy.lifecycle === "draft"
      ? "review"
      : selectedPolicy.lifecycle === "review"
        ? "approved"
        : selectedPolicy.lifecycle === "approved"
          ? "pilot"
          : selectedPolicy.lifecycle === "pilot"
            ? "active"
            : selectedPolicy.lifecycle === "active"
              ? "paused"
              : selectedPolicy.lifecycle === "paused"
                ? "pilot"
                : null
    : null;
  const strategyCount = strategies.length;
  const unvalidatedStrategyCount = strategies.filter(
    (strategy) => getStrategyValidationStatus(strategy) !== "validated",
  ).length;
  const missingBacktestCount = strategies.filter(
    (strategy) => strategy.backtests === 0,
  ).length;
  const deployedStrategyCount = strategies.filter(
    (strategy) => strategy.deployments > 0,
  ).length;
  const highConfidenceCount = strategies.filter(
    (strategy) => strategy.latestConfidence.score >= 70,
  ).length;
  const registryPriorityItems: WorkflowReadinessItem[] = [
    {
      id: "inventory",
      label: "Version inventory",
      description:
        strategyCount > 0
          ? `${strategyCount} strategy version${strategyCount === 1 ? "" : "s"} available for review.`
          : "Create a strategy version before research can be compared.",
      status: strategyCount > 0 ? "complete" : "blocked",
      statusLabel: strategyCount > 0 ? `${strategyCount} versions` : "empty",
      targetScreen: "strategy-builder",
      actionLabel: "Create strategy",
    },
    {
      id: "validation",
      label: "Asset validation",
      description:
        strategyCount === 0
          ? "Create a strategy version before validation can run."
          : unvalidatedStrategyCount === 0
            ? "All listed versions have validated tradable assets."
            : `${unvalidatedStrategyCount} version${unvalidatedStrategyCount === 1 ? "" : "s"} need asset validation.`,
      status:
        strategyCount === 0
          ? "blocked"
          : unvalidatedStrategyCount === 0
            ? "complete"
            : "blocked",
      statusLabel:
        strategyCount === 0
          ? "missing"
          : unvalidatedStrategyCount === 0
            ? "validated"
            : `${unvalidatedStrategyCount} blocked`,
      targetScreen: "strategy-detail",
      actionLabel: "Review strategy",
    },
    {
      id: "confidence",
      label: "Confidence coverage",
      description:
        strategyCount === 0
          ? "Create a strategy version before confidence can be assessed."
          : highConfidenceCount === strategyCount
            ? "Every version has a high confidence signal for ranking."
            : `${highConfidenceCount}/${strategyCount} versions meet the high confidence threshold.`,
      status:
        strategyCount === 0
          ? "blocked"
          : highConfidenceCount === strategyCount
            ? "complete"
            : "pending",
      statusLabel:
        strategyCount === 0
          ? "missing"
          : `${highConfidenceCount}/${strategyCount} high`,
      targetScreen: "confidence-center",
      actionLabel: "Open confidence",
    },
    {
      id: "backtests",
      label: "Backtest evidence",
      description:
        strategyCount === 0
          ? "Create a strategy version before backtest evidence can run."
          : missingBacktestCount === 0
            ? "Every version has deterministic backtest evidence."
            : `${missingBacktestCount} version${missingBacktestCount === 1 ? "" : "s"} still need backtest evidence.`,
      status:
        strategyCount === 0
          ? "blocked"
          : missingBacktestCount === 0
            ? "complete"
            : "pending",
      statusLabel:
        strategyCount === 0
          ? "missing"
          : `${strategyCount - missingBacktestCount}/${strategyCount} covered`,
      targetScreen: "backtest-lab",
      actionLabel: "Open backtests",
    },
    {
      id: "deployments",
      label: "Paper deployment",
      description:
        deployedStrategyCount > 0
          ? `${deployedStrategyCount} version${deployedStrategyCount === 1 ? "" : "s"} have paper deployment coverage.`
          : "No listed versions have paper deployment coverage yet.",
      status:
        strategyCount === 0
          ? "blocked"
          : deployedStrategyCount > 0
            ? "complete"
            : "pending",
      statusLabel:
        deployedStrategyCount > 0
          ? `${deployedStrategyCount} deployed`
          : "not deployed",
      targetScreen: "paper-deployments",
      actionLabel: "Open deployments",
    },
  ];
  const registryReadyCount = registryPriorityItems.filter(
    (item) => item.status === "complete",
  ).length;
  const nextRegistryPriorityItem = registryPriorityItems.find(
    (item) => item.status !== "complete",
  );

  useEffect(() => {
    if (strategies.length === 0) {
      setSelectedStrategyId(null);
      setEditingStrategyId(null);
      setDeleteConfirmationId(null);
      return;
    }
    if (
      !selectedStrategyId ||
      !strategies.some((strategy) => strategy.strategyId === selectedStrategyId)
    ) {
      setSelectedStrategyId(strategies[0].strategyId);
    }
    if (
      editingStrategyId &&
      !strategies.some((strategy) => strategy.strategyId === editingStrategyId)
    ) {
      setEditingStrategyId(null);
    }
    if (
      deleteConfirmationId &&
      !strategies.some(
        (strategy) => strategy.strategyId === deleteConfirmationId,
      )
    ) {
      setDeleteConfirmationId(null);
    }
  }, [deleteConfirmationId, editingStrategyId, selectedStrategyId, strategies]);

  function updateSingleBuilder(key: keyof typeof singleBuilder, value: string) {
    setSingleBuilder((current) => ({ ...current, [key]: value }));
    setSingleBuilderError("");
  }

  function updateTwoBuilder(key: keyof typeof twoBuilder, value: string) {
    setTwoBuilder((current) => ({ ...current, [key]: value }));
    setTwoBuilderError("");
  }

  function submitSingleBuilder() {
    const symbol = singleBuilder.symbol.trim().toUpperCase();
    const cashBufferPct = Number(singleBuilder.cashBufferPct);
    const maxStockAllocationPct = Number(singleBuilder.maxStockAllocationPct);
    const entryMovingAverageDays = Number(singleBuilder.entryMovingAverageDays);
    const exitMovingAverageDays = Number(singleBuilder.exitMovingAverageDays);
    const rebalanceDriftThresholdPct = Number(
      singleBuilder.rebalanceDriftThresholdPct,
    );

    if (!/^[A-Z]{1,5}$/.test(symbol) || symbol === "CASH") {
      setSingleBuilderError("Unsupported symbol");
      return;
    }
    if (maxStockAllocationPct > 100 - cashBufferPct) {
      setSingleBuilderError("Cash buffer conflict");
      return;
    }

    onCreateSingleStockStrategy({
      name: singleBuilder.name,
      symbol,
      source: singleBuilder.source,
      cashBufferPct,
      maxStockAllocationPct,
      entryMovingAverageDays,
      exitMovingAverageDays,
      rebalanceDriftThresholdPct,
      thesis: singleBuilder.thesis,
      cadence: singleBuilder.cadence,
      reviewDate: singleBuilder.reviewDate || null,
      targetUnit: singleBuilder.targetUnit,
      targetRangeMin: Number(singleBuilder.targetRangeMin),
      targetRangeMax: Number(singleBuilder.targetRangeMax),
      sentimentTriggers: singleBuilder.sentimentTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      conditionTriggers: singleBuilder.conditionTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      positionSizePct: Number(singleBuilder.positionSizePct),
      exitPlan: singleBuilder.exitPlan
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
    });
  }

  function submitTwoBuilder() {
    const primarySymbol = twoBuilder.primarySymbol.trim().toUpperCase();
    const secondarySymbol = twoBuilder.secondarySymbol.trim().toUpperCase();
    const stockAllocations = [
      Number(twoBuilder.primaryStockAllocationPct),
      Number(twoBuilder.secondaryStockAllocationPct),
    ];
    const cashBufferPct = Number(twoBuilder.cashBufferPct);
    const targetCashAllocationPct = Number(twoBuilder.targetCashAllocationPct);
    const relativeStrengthLookbackDays = Number(
      twoBuilder.relativeStrengthLookbackDays,
    );
    const cashDefenseMovingAverageDays = Number(
      twoBuilder.cashDefenseMovingAverageDays,
    );
    const rebalanceDriftThresholdPct = Number(
      twoBuilder.rebalanceDriftThresholdPct,
    );

    if (
      !/^[A-Z]{1,5}$/.test(primarySymbol) ||
      !/^[A-Z]{1,5}$/.test(secondarySymbol) ||
      primarySymbol === "CASH" ||
      secondarySymbol === "CASH"
    ) {
      setTwoBuilderError("Unsupported symbol");
      return;
    }
    if (primarySymbol === secondarySymbol) {
      setTwoBuilderError("Use two distinct symbols");
      return;
    }
    if (stockAllocations.some((allocation) => allocation <= 0)) {
      setTwoBuilderError("Stock targets must be positive");
      return;
    }
    if (
      Math.round(
        (stockAllocations[0] + stockAllocations[1] + targetCashAllocationPct) *
          100,
      ) /
        100 !==
      100
    ) {
      setTwoBuilderError("Targets must sum to 100%");
      return;
    }
    if (targetCashAllocationPct < cashBufferPct) {
      setTwoBuilderError("Cash target below buffer");
      return;
    }

    onCreateTwoStockStrategy({
      name: twoBuilder.name,
      primarySymbol,
      secondarySymbol,
      source: twoBuilder.source,
      cashBufferPct,
      primaryStockAllocationPct: stockAllocations[0],
      secondaryStockAllocationPct: stockAllocations[1],
      targetCashAllocationPct,
      relativeStrengthLookbackDays,
      cashDefenseMovingAverageDays,
      rebalanceDriftThresholdPct,
      thesis: twoBuilder.thesis,
      cadence: twoBuilder.cadence,
      reviewDate: twoBuilder.reviewDate || null,
      targetUnit: twoBuilder.targetUnit,
      targetRangeMin: Number(twoBuilder.targetRangeMin),
      targetRangeMax: Number(twoBuilder.targetRangeMax),
      sentimentTriggers: twoBuilder.sentimentTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      conditionTriggers: twoBuilder.conditionTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      exitPlan: twoBuilder.exitPlan
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
    });
  }

  function startPolicyEdit(strategy: Strategy) {
    const policy = policies.find(
      (candidate) => candidate.strategyId === strategy.strategyId,
    );
    if (!policy) {
      setPolicyEditorError("Policy details are unavailable for this strategy.");
      return;
    }
    setSelectedStrategyId(strategy.strategyId);
    setEditingDraftId(null);
    setDeleteConfirmationId(null);
    setEditingStrategyId(strategy.strategyId);
    setPolicyEditorError("");
    setPolicyEditor({
      targetUnit: policy.target.unit,
      targetMode:
        policy.target.value !== null
          ? "value"
          : policy.target.rangeMin !== null || policy.target.rangeMax !== null
            ? "range"
            : "none",
      targetValue:
        policy.target.value === null ? "" : String(policy.target.value),
      targetRangeMin:
        policy.target.rangeMin === null ? "" : String(policy.target.rangeMin),
      targetRangeMax:
        policy.target.rangeMax === null ? "" : String(policy.target.rangeMax),
      ruleDays: String(
        (policy.strategyType === "single_stock_vs_cash"
          ? policy.executionRules.exit?.movingAverageDays
          : policy.executionRules.cashDefense?.movingAverageDays) ?? "",
      ),
      exitPlan: policy.exitPlan.join(", "),
      reason: "",
    });
  }

  function updatePolicyEditor(key: keyof typeof policyEditor, value: string) {
    setPolicyEditor((current) => ({ ...current, [key]: value }));
    setPolicyEditorError("");
  }

  async function submitPolicyEdit() {
    if (!editingStrategyId) return;
    const policy = policies.find(
      (candidate) => candidate.strategyId === editingStrategyId,
    );
    if (!policy) {
      setPolicyEditorError("Policy details are unavailable for this strategy.");
      return;
    }
    const reason = policyEditor.reason.trim();
    if (!reason) {
      setPolicyEditorError("Describe why this policy is changing.");
      return;
    }
    const ruleDays = Number(policyEditor.ruleDays);
    if (
      policyEditor.ruleDays.trim() !== "" &&
      (!Number.isInteger(ruleDays) || ruleDays < 2 || ruleDays > 300)
    ) {
      setPolicyEditorError("Moving-average days must be between 2 and 300.");
      return;
    }

    const request: StrategyPolicyRevisionRequest = {
      targetUnit: policyEditor.targetUnit,
      exitPlan: policyEditor.exitPlan
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      reason,
    };
    if (policyEditor.targetMode === "value") {
      if (policyEditor.targetValue.trim() === "") {
        setPolicyEditorError("Enter a target value.");
        return;
      }
      request.targetValue = Number(policyEditor.targetValue);
    } else if (policyEditor.targetMode === "range") {
      request.targetRangeMin =
        policyEditor.targetRangeMin.trim() === ""
          ? null
          : Number(policyEditor.targetRangeMin);
      request.targetRangeMax =
        policyEditor.targetRangeMax.trim() === ""
          ? null
          : Number(policyEditor.targetRangeMax);
      if (
        request.targetRangeMin !== null &&
        request.targetRangeMax !== null &&
        request.targetRangeMin > request.targetRangeMax
      ) {
        setPolicyEditorError("Target minimum cannot exceed the maximum.");
        return;
      }
    } else {
      request.targetValue = null;
    }
    if (policy.strategyType === "single_stock_vs_cash") {
      request.exitMovingAverageDays =
        policyEditor.ruleDays.trim() === "" ? null : ruleDays;
    } else {
      request.cashDefenseMovingAverageDays =
        policyEditor.ruleDays.trim() === "" ? null : ruleDays;
    }

    setIsSavingPolicy(true);
    const saved = await onUpdateStrategyPolicy(editingStrategyId, request);
    setIsSavingPolicy(false);
    if (saved) {
      setEditingStrategyId(null);
      setPolicyEditorError("");
    }
  }

  async function confirmDeleteStrategy() {
    if (!deleteConfirmationId) return;
    const strategy = strategies.find(
      (candidate) => candidate.strategyId === deleteConfirmationId,
    );
    if (!strategy || strategy.deployments > 0) return;
    setIsDeletingStrategy(true);
    const deleted = await onUpdateStrategyLifecycle(
      deleteConfirmationId,
      "retired",
    );
    setIsDeletingStrategy(false);
    if (deleted) {
      setDeleteConfirmationId(null);
      setEditingStrategyId(null);
    }
  }

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Strategy Registry Priorities</h3>
            <p className="body-copy">
              Identify which versions need validation, confidence, backtest, or
              deployment work before promotion.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={`${registryReadyCount}/${registryPriorityItems.length} ready`}
              tone={
                registryReadyCount === registryPriorityItems.length
                  ? "good"
                  : "neutral"
              }
            />
            <StatusChip
              label={getReadinessSummaryLabel(registryPriorityItems)}
              tone={getReadinessSummaryTone(registryPriorityItems)}
            />
          </div>
        </div>
        <CompactReadinessGrid
          className="registry-priority-grid"
          items={registryPriorityItems}
          onNavigate={onNavigate}
        />
        <div className="registry-priority-footer">
          <span>
            {nextRegistryPriorityItem
              ? `Next: ${nextRegistryPriorityItem.label} - ${nextRegistryPriorityItem.statusLabel}`
              : "All registry priorities are ready for review."}
          </span>
          {nextRegistryPriorityItem && (
            <button
              onClick={() => onNavigate(nextRegistryPriorityItem.targetScreen)}
              type="button"
            >
              {nextRegistryPriorityItem.actionLabel}
            </button>
          )}
        </div>
      </section>

      <section className="surface">
        <h3>Single-Stock Strategy Builder</h3>
        <div className="form-grid strategy-builder-grid">
          <label>
            <span>Name</span>
            <input
              onChange={(event) =>
                updateSingleBuilder("name", event.target.value)
              }
              value={singleBuilder.name}
            />
          </label>
          <label>
            <span>Thesis</span>
            <textarea
              onChange={(event) =>
                updateSingleBuilder("thesis", event.target.value)
              }
              value={singleBuilder.thesis}
            />
          </label>
          <label>
            <span>Cadence</span>
            <select
              onChange={(event) =>
                updateSingleBuilder("cadence", event.target.value)
              }
              value={singleBuilder.cadence}
            >
              <option value="long_term">Long term</option>
              <option value="daily">Daily</option>
              <option value="weekly">Weekly</option>
            </select>
          </label>
          <label>
            <span>Review date</span>
            <input
              type="date"
              onChange={(event) =>
                updateSingleBuilder("reviewDate", event.target.value)
              }
              value={singleBuilder.reviewDate}
            />
          </label>
          <label>
            <span>Target unit</span>
            <select
              onChange={(event) =>
                updateSingleBuilder("targetUnit", event.target.value)
              }
              value={singleBuilder.targetUnit}
            >
              <option value="price">Share price</option>
              <option value="portfolio_value">Portfolio value</option>
            </select>
          </label>
          <label>
            <span>Position size %</span>
            <input
              type="number"
              onChange={(event) =>
                updateSingleBuilder("positionSizePct", event.target.value)
              }
              value={singleBuilder.positionSizePct}
            />
          </label>
          <label>
            <span>Target range min</span>
            <input
              type="number"
              onChange={(event) =>
                updateSingleBuilder("targetRangeMin", event.target.value)
              }
              value={singleBuilder.targetRangeMin}
            />
          </label>
          <label>
            <span>Target range max</span>
            <input
              type="number"
              onChange={(event) =>
                updateSingleBuilder("targetRangeMax", event.target.value)
              }
              value={singleBuilder.targetRangeMax}
            />
          </label>
          <label>
            <span>Exit plan</span>
            <input
              onChange={(event) =>
                updateSingleBuilder("exitPlan", event.target.value)
              }
              value={singleBuilder.exitPlan}
            />
          </label>
          <label>
            <span>Sentiment triggers</span>
            <input
              onChange={(event) =>
                updateSingleBuilder("sentimentTriggers", event.target.value)
              }
              value={singleBuilder.sentimentTriggers}
            />
          </label>
          <label>
            <span>Condition triggers</span>
            <input
              onChange={(event) =>
                updateSingleBuilder("conditionTriggers", event.target.value)
              }
              value={singleBuilder.conditionTriggers}
            />
          </label>
          <label>
            <span>Stock symbol</span>
            <input
              onChange={(event) =>
                updateSingleBuilder("symbol", event.target.value)
              }
              value={singleBuilder.symbol}
            />
          </label>
          <label>
            <span>Cash buffer</span>
            <input
              onChange={(event) =>
                updateSingleBuilder("cashBufferPct", event.target.value)
              }
              type="number"
              value={singleBuilder.cashBufferPct}
            />
          </label>
          <label>
            <span>Max stock</span>
            <input
              onChange={(event) =>
                updateSingleBuilder("maxStockAllocationPct", event.target.value)
              }
              type="number"
              value={singleBuilder.maxStockAllocationPct}
            />
          </label>
          <label>
            <span>Entry MA days</span>
            <input
              onChange={(event) =>
                updateSingleBuilder(
                  "entryMovingAverageDays",
                  event.target.value,
                )
              }
              type="number"
              value={singleBuilder.entryMovingAverageDays}
            />
          </label>
          <label>
            <span>Exit MA days</span>
            <input
              onChange={(event) =>
                updateSingleBuilder("exitMovingAverageDays", event.target.value)
              }
              type="number"
              value={singleBuilder.exitMovingAverageDays}
            />
          </label>
          <label>
            <span>Rebalance drift</span>
            <input
              onChange={(event) =>
                updateSingleBuilder(
                  "rebalanceDriftThresholdPct",
                  event.target.value,
                )
              }
              type="number"
              value={singleBuilder.rebalanceDriftThresholdPct}
            />
          </label>
        </div>
        <div className="action-row">
          <button onClick={submitSingleBuilder} type="button">
            Create strategy version
          </button>
          {singleBuilderError && (
            <StatusChip label={singleBuilderError} tone="danger" />
          )}
        </div>
      </section>

      <section className="surface">
        <h3>Two-Stock Strategy Builder</h3>
        <div className="form-grid strategy-builder-grid">
          <label>
            <span>Name</span>
            <input
              onChange={(event) => updateTwoBuilder("name", event.target.value)}
              value={twoBuilder.name}
            />
          </label>
          <label>
            <span>Primary symbol</span>
            <input
              onChange={(event) =>
                updateTwoBuilder("primarySymbol", event.target.value)
              }
              value={twoBuilder.primarySymbol}
            />
          </label>
          <label>
            <span>Secondary symbol</span>
            <input
              onChange={(event) =>
                updateTwoBuilder("secondarySymbol", event.target.value)
              }
              value={twoBuilder.secondarySymbol}
            />
          </label>
          <label>
            <span>Cash buffer</span>
            <input
              onChange={(event) =>
                updateTwoBuilder("cashBufferPct", event.target.value)
              }
              type="number"
              value={twoBuilder.cashBufferPct}
            />
          </label>
          <label>
            <span>Primary target</span>
            <input
              onChange={(event) =>
                updateTwoBuilder(
                  "primaryStockAllocationPct",
                  event.target.value,
                )
              }
              type="number"
              value={twoBuilder.primaryStockAllocationPct}
            />
          </label>
          <label>
            <span>Secondary target</span>
            <input
              onChange={(event) =>
                updateTwoBuilder(
                  "secondaryStockAllocationPct",
                  event.target.value,
                )
              }
              type="number"
              value={twoBuilder.secondaryStockAllocationPct}
            />
          </label>
          <label>
            <span>Cash target</span>
            <input
              onChange={(event) =>
                updateTwoBuilder("targetCashAllocationPct", event.target.value)
              }
              type="number"
              value={twoBuilder.targetCashAllocationPct}
            />
          </label>
          <label>
            <span>Strength lookback</span>
            <input
              onChange={(event) =>
                updateTwoBuilder(
                  "relativeStrengthLookbackDays",
                  event.target.value,
                )
              }
              type="number"
              value={twoBuilder.relativeStrengthLookbackDays}
            />
          </label>
          <label>
            <span>Cash defense MA</span>
            <input
              onChange={(event) =>
                updateTwoBuilder(
                  "cashDefenseMovingAverageDays",
                  event.target.value,
                )
              }
              type="number"
              value={twoBuilder.cashDefenseMovingAverageDays}
            />
          </label>
          <label>
            <span>Rebalance drift</span>
            <input
              onChange={(event) =>
                updateTwoBuilder(
                  "rebalanceDriftThresholdPct",
                  event.target.value,
                )
              }
              type="number"
              value={twoBuilder.rebalanceDriftThresholdPct}
            />
          </label>
        </div>
        <div className="action-row">
          <button onClick={submitTwoBuilder} type="button">
            Create two-stock version
          </button>
          {twoBuilderError && (
            <StatusChip label={twoBuilderError} tone="danger" />
          )}
        </div>
      </section>

      <section className="surface">
        <h3>Strategy Versions</h3>
        <div className="table strategy-table">
          <div className="table-row table-head">
            <span>Strategy</span>
            <span>Universe</span>
            <span>Version</span>
            <span>Lifecycle</span>
            <span>Cash</span>
            <span>Confidence</span>
            <span>Validation</span>
            <span>Actions</span>
          </div>
          {strategies.map((strategy) => (
            <div
              className={`table-row${selectedStrategy?.strategyId === strategy.strategyId ? " is-selected" : ""}`}
              key={strategy.strategyVersionId}
            >
              <span>
                <button
                  className="strategy-name-button"
                  onClick={() => setSelectedStrategyId(strategy.strategyId)}
                  type="button"
                >
                  {strategy.name}
                </button>
              </span>
              <span>{strategy.universeSymbols.join(" + ")}</span>
              <span>{strategy.version}</span>
              <span>{strategy.lifecycle}</span>
              <span>{formatPercent(strategy.targetCashAllocationPct)}</span>
              <span>
                {strategy.latestConfidence.label}{" "}
                {strategy.latestConfidence.score}/100
              </span>
              <span>
                <StatusChip
                  label={getStrategyValidationStatus(strategy)}
                  tone={
                    getStrategyValidationStatus(strategy) === "validated"
                      ? "good"
                      : "warn"
                  }
                />
              </span>
              <span className="strategy-row-actions">
                <button
                  className="secondary-action"
                  onClick={() => startPolicyEdit(strategy)}
                  type="button"
                >
                  Edit policy
                </button>
                {strategy.lifecycle === "draft" &&
                  policies.some(
                    (item) => item.strategyId === strategy.strategyId,
                  ) && (
                    <button
                      className="secondary-action"
                      onClick={() => {
                        setEditingStrategyId(null);
                        setDeleteConfirmationId(null);
                        setDraftUpdateMessage("");
                        setEditingDraftId(strategy.strategyId);
                      }}
                      type="button"
                    >
                      Edit draft
                    </button>
                  )}
                <button
                  className="danger-action"
                  disabled={strategy.deployments > 0}
                  onClick={() => {
                    setSelectedStrategyId(strategy.strategyId);
                    setEditingStrategyId(null);
                    setEditingDraftId(null);
                    setDeleteConfirmationId(strategy.strategyId);
                  }}
                  title={
                    strategy.deployments > 0
                      ? "Remove paper deployments before deleting this strategy."
                      : "Delete this strategy from active screens."
                  }
                  type="button"
                >
                  Delete
                </button>
              </span>
            </div>
          ))}
        </div>

        {deleteConfirmationId && (
          <div className="strategy-delete-confirmation" role="alert">
            <div>
              <strong>
                Delete{" "}
                {strategies.find(
                  (strategy) => strategy.strategyId === deleteConfirmationId,
                )?.name ?? "this strategy"}
                ?
              </strong>
              <p className="body-copy">
                It will disappear from active screens. Its policy and audit
                history will be retained.
              </p>
            </div>
            <div className="action-row">
              <button
                className="danger-action"
                disabled={isDeletingStrategy}
                onClick={confirmDeleteStrategy}
                type="button"
              >
                {isDeletingStrategy ? "Deleting…" : "Confirm delete"}
              </button>
              <button
                disabled={isDeletingStrategy}
                onClick={() => setDeleteConfirmationId(null)}
                type="button"
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        {editingStrategyId && (
          <div className="strategy-policy-editor">
            <div>
              <h4>
                Edit{" "}
                {strategies.find(
                  (strategy) => strategy.strategyId === editingStrategyId,
                )?.name ?? "strategy"}{" "}
                policy
              </h4>
              <p className="body-copy">
                This creates an audited policy revision. Strategy name, symbols,
                and version remain immutable.
              </p>
            </div>
            <div className="form-grid strategy-policy-editor-grid">
              <label>
                <span>Target unit</span>
                <select
                  onChange={(event) =>
                    updatePolicyEditor("targetUnit", event.target.value)
                  }
                  value={policyEditor.targetUnit}
                >
                  <option value="price">Price</option>
                  <option value="portfolio_value">Portfolio value</option>
                </select>
              </label>
              <label>
                <span>Target format</span>
                <select
                  onChange={(event) =>
                    updatePolicyEditor("targetMode", event.target.value)
                  }
                  value={policyEditor.targetMode}
                >
                  <option value="range">Range</option>
                  <option value="value">Single value</option>
                  <option value="none">No target</option>
                </select>
              </label>
              {policyEditor.targetMode === "value" && (
                <label>
                  <span>Target value</span>
                  <input
                    min="0"
                    onChange={(event) =>
                      updatePolicyEditor("targetValue", event.target.value)
                    }
                    type="number"
                    value={policyEditor.targetValue}
                  />
                </label>
              )}
              {policyEditor.targetMode === "range" && (
                <>
                  <label>
                    <span>Target minimum</span>
                    <input
                      min="0"
                      onChange={(event) =>
                        updatePolicyEditor("targetRangeMin", event.target.value)
                      }
                      type="number"
                      value={policyEditor.targetRangeMin}
                    />
                  </label>
                  <label>
                    <span>Target maximum</span>
                    <input
                      min="0"
                      onChange={(event) =>
                        updatePolicyEditor("targetRangeMax", event.target.value)
                      }
                      type="number"
                      value={policyEditor.targetRangeMax}
                    />
                  </label>
                </>
              )}
              <label>
                <span>
                  {policies.find(
                    (policy) => policy.strategyId === editingStrategyId,
                  )?.strategyType === "single_stock_vs_cash"
                    ? "Exit moving average"
                    : "Cash-defense moving average"}
                </span>
                <input
                  max="300"
                  min="2"
                  onChange={(event) =>
                    updatePolicyEditor("ruleDays", event.target.value)
                  }
                  type="number"
                  value={policyEditor.ruleDays}
                />
              </label>
              <label>
                <span>Exit plan</span>
                <input
                  onChange={(event) =>
                    updatePolicyEditor("exitPlan", event.target.value)
                  }
                  type="text"
                  value={policyEditor.exitPlan}
                />
              </label>
              <label className="strategy-policy-reason">
                <span>Revision reason</span>
                <input
                  maxLength={500}
                  onChange={(event) =>
                    updatePolicyEditor("reason", event.target.value)
                  }
                  placeholder="Why is this policy changing?"
                  type="text"
                  value={policyEditor.reason}
                />
              </label>
            </div>
            {policyEditorError && (
              <p className="form-error" role="alert">
                {policyEditorError}
              </p>
            )}
            <div className="action-row">
              <button
                disabled={isSavingPolicy}
                onClick={submitPolicyEdit}
                type="button"
              >
                {isSavingPolicy ? "Saving…" : "Save policy revision"}
              </button>
              <button
                disabled={isSavingPolicy}
                onClick={() => {
                  setEditingStrategyId(null);
                  setPolicyEditorError("");
                }}
                type="button"
              >
                Cancel
              </button>
            </div>
          </div>
        )}
        {editingDraftId &&
          (() => {
            const policy = policies.find(
              (item) => item.strategyId === editingDraftId,
            );
            const strategy = strategies.find(
              (item) => item.strategyId === editingDraftId,
            );
            return policy && strategy && policy.lifecycle === "draft" ? (
              <StrategyDraftEditor
                key={`${policy.platformAccountId}:${policy.strategyId}`}
                policy={policy}
                strategy={strategy}
                onSave={async (id, accountId, request) => {
                  await onUpdateStrategyDraft(id, accountId, request);
                  setDraftUpdateMessage("Draft saved.");
                }}
                onClose={() => setEditingDraftId(null)}
              />
            ) : null;
          })()}
        {draftUpdateMessage && <p role="status">{draftUpdateMessage}</p>}
      </section>

      {selectedStrategy && (
        <section className="surface">
          <h3>Version Definition</h3>
          <dl className="definition-list">
            {selectedPolicy && (
              <>
                <div>
                  <dt>Policy lifecycle</dt>
                  <dd>{selectedPolicy.lifecycle}</dd>
                </div>
                <div>
                  <dt>Policy version</dt>
                  <dd>{selectedPolicy.policyVersion}</dd>
                </div>
                <div>
                  <dt>Position cap</dt>
                  <dd>
                    {selectedPolicy.positionSizePct === null
                      ? "Not set"
                      : formatPercent(selectedPolicy.positionSizePct)}
                  </dd>
                </div>
                <div>
                  <dt>Target unit</dt>
                  <dd>{selectedPolicy.target.unit}</dd>
                </div>
                <div>
                  <dt>Exit plan</dt>
                  <dd>{selectedPolicy.exitPlan.join(" · ") || "Not set"}</dd>
                </div>
              </>
            )}
            <div>
              <dt>Source</dt>
              <dd>{formatSource(selectedStrategy.source)}</dd>
            </div>
            <div>
              <dt>Target allocation</dt>
              <dd>{getTargetAllocationLabel(selectedStrategy)}</dd>
            </div>
            <div>
              <dt>Latest confidence</dt>
              <dd>
                {selectedStrategy.latestConfidence.label}{" "}
                {selectedStrategy.latestConfidence.score}/100,{" "}
                {selectedStrategy.latestConfidence.source}
              </dd>
            </div>
            <div>
              <dt>Asset validation</dt>
              <dd>{getAssetValidationLabel(selectedStrategy)}</dd>
            </div>
            {getStrategyRuleDefinitions(selectedStrategy).map(
              ([label, rule]) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>{formatRule(rule)}</dd>
                </div>
              ),
            )}
            <div>
              <dt>Version state</dt>
              <dd>
                {selectedStrategy.versionImmutable
                  ? "Immutable after creation"
                  : "Editable draft"}
              </dd>
            </div>
            <div>
              <dt>Confidence limits</dt>
              <dd className="status-stack">
                {selectedStrategy.latestConfidence.limitations.map(
                  (limitation: string) => (
                    <StatusChip key={limitation} label={limitation} />
                  ),
                )}
              </dd>
            </div>
          </dl>
          {selectedPolicy && nextLifecycle && (
            <div className="action-row">
              <button
                onClick={() =>
                  onUpdateStrategyLifecycle(
                    selectedPolicy.strategyId,
                    nextLifecycle,
                  )
                }
                type="button"
              >
                Move to {nextLifecycle}
              </button>
              <span className="body-copy">
                {selectedPolicy.approvalHistory.length} audit event
                {selectedPolicy.approvalHistory.length === 1 ? "" : "s"}
              </span>
            </div>
          )}
        </section>
      )}

      {selectedDecision && (
        <section className="surface">
          <h3>Current Decision</h3>
          <div className="summary-grid">
            <Metric
              label="Action"
              value={
                <StatusChip
                  label={selectedDecision.action}
                  tone={getDecisionTone(selectedDecision.action)}
                />
              }
            />
            <Metric
              label="Stock drift"
              value={formatPercent(selectedDecision.driftPct)}
            />
            <Metric
              label="Data freshness"
              value={selectedDecision.dataFreshnessStatus}
            />
            <Metric
              label="Risk gate"
              value={selectedDecision.riskCheckStatus}
            />
          </div>
          <div className="table compact">
            <div className="table-row table-head">
              <span>Holding</span>
              <span>Current</span>
              <span>Target</span>
              <span>Drift</span>
            </div>
            {selectedDecision.allocationDrift.map((allocation) => (
              <div className="table-row" key={allocation.symbol}>
                <span>{allocation.symbol}</span>
                <span>{formatPercent(allocation.currentAllocationPct)}</span>
                <span>{formatPercent(allocation.targetAllocationPct)}</span>
                <span>{formatPercent(allocation.driftPct)}</span>
              </div>
            ))}
          </div>
          <dl className="definition-list">
            <div>
              <dt>Order intent</dt>
              <dd>
                {selectedDecision.orderIntentAllowed
                  ? "Eligible for preview"
                  : "Not generated"}
              </dd>
            </div>
            <div>
              <dt>Confidence</dt>
              <dd>
                {selectedDecision.confidenceSnapshot.label}{" "}
                {selectedDecision.confidenceSnapshot.score}/100
              </dd>
            </div>
            <div>
              <dt>Reason codes</dt>
              <dd className="status-stack">
                {selectedDecision.reasonCodes.map((reasonCode) => (
                  <StatusChip key={reasonCode} label={reasonCode} />
                ))}
              </dd>
            </div>
          </dl>
        </section>
      )}
    </div>
  );
}

function BacktestLabScreen({
  accountId,
  backtests,
  isPollingProgress,
  jobs,
  onCreateBacktest,
  onNavigate,
  onSelectBacktest,
  progressLastUpdatedAt,
  progressPollError,
  strategies,
  token,
}: {
  accountId?: string;
  backtests: Backtest[];
  isPollingProgress: boolean;
  jobs: Job[];
  onCreateBacktest: (input: CreateBacktestRequest) => Promise<BacktestResult>;
  onNavigate: (screen: ScreenId) => void;
  onSelectBacktest: (id: string) => void;
  progressLastUpdatedAt: string;
  progressPollError: string;
  strategies: Strategy[];
  token?: string | null;
}) {
  const [strategyVersionId, setStrategyVersionId] = useState("");
  const [startDate, setStartDate] = useState("2021-01-01");
  const [endDate, setEndDate] = useState("2025-12-31");
  const [capital, setCapital] = useState("100000");
  const [benchmark, setBenchmark] = useState("SPY");
  const [adjustment, setAdjustment] =
    useState<CreateBacktestRequest["adjustment"]>("all");
  const [fees, setFees] = useState("0");
  const [slippage, setSlippage] = useState("0");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submissionError, setSubmissionError] = useState("");
  const supportedStrategies = strategies.filter(
    (item) => item.strategyType === "single_stock_vs_cash",
  );
  const selectedStrategy =
    supportedStrategies.find(
      (item) => item.strategyVersionId === strategyVersionId,
    ) ?? supportedStrategies[0];

  async function submitBacktest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      isSubmitting ||
      !selectedStrategy ||
      selectedStrategy.strategyType !== "single_stock_vs_cash"
    )
      return;
    if (startDate >= endDate) {
      setSubmissionError("The end date must be after the start date.");
      return;
    }
    setIsSubmitting(true);
    setSubmissionError("");
    try {
      const result = await onCreateBacktest({
        strategyVersionId: selectedStrategy.strategyVersionId,
        symbol: selectedStrategy.universeSymbols[0],
        startDate,
        endDate,
        initialCapital: Number(capital),
        benchmarkSymbol: benchmark.trim().toUpperCase(),
        timeframe: "1Day",
        adjustment,
        feesPct: Number(fees),
        slippagePct: Number(slippage),
      });
      onSelectBacktest(result.backtestId);
      onNavigate("backtest-detail");
    } catch (error) {
      setSubmissionError(
        error instanceof Error ? error.message : "Unable to run backtest.",
      );
    } finally {
      setIsSubmitting(false);
    }
  }
  const progressJobs = jobs.filter((job) =>
    /backtest|confidence|optimization/i.test(job.name),
  );
  const activeJobs = progressJobs.filter(
    (job) => job.status === "queued" || job.status === "running",
  );
  const failedJobs = progressJobs.filter(
    (job) => job.status === "failed" || job.status === "cancelled",
  );
  const completedBacktests = backtests.filter(
    (backtest) => backtest.status === "completed",
  );
  const completedBacktestsWithEvidence = completedBacktests.filter(
    (backtest) =>
      Boolean(backtest.inputHash) &&
      Boolean(backtest.requestId) &&
      Boolean(backtest.marketDataContentHash) &&
      backtest.barCount > 0,
  );
  const missingDataBacktests = completedBacktests.filter(
    (backtest) => backtest.missingDataFlags.length > 0,
  );
  const backtestRunReadinessItems: WorkflowReadinessItem[] = [
    {
      id: "strategy",
      label: "Strategy selection",
      description:
        strategies.length > 0
          ? `${strategies.length} strategy version${strategies.length === 1 ? "" : "s"} available for backtesting.`
          : "Create or select a strategy version before running a backtest.",
      status: strategies.length > 0 ? "complete" : "blocked",
      statusLabel:
        strategies.length > 0 ? `${strategies.length} versions` : "missing",
      targetScreen: "strategy-registry",
      actionLabel: "Open registry",
    },
    {
      id: "job-health",
      label: "Job health",
      description:
        failedJobs.length > 0
          ? `${failedJobs.length} failed research job${failedJobs.length === 1 ? "" : "s"} need review; they do not block this request.`
          : activeJobs.length > 0
            ? `${activeJobs.length} separate research job${activeJobs.length === 1 ? " is" : "s are"} still running.`
            : "No failed background research jobs need review.",
      status:
        failedJobs.length > 0
          ? "error"
          : activeJobs.length > 0
            ? "pending"
            : "complete",
      statusLabel:
        failedJobs.length > 0
          ? `${failedJobs.length} failed`
          : activeJobs.length > 0
            ? `${activeJobs.length} active`
            : "clear",
      targetScreen: "research-management",
      actionLabel: "Open jobs",
    },
    {
      id: "completed-run",
      label: "Completed run",
      description:
        completedBacktests.length > 0
          ? `${completedBacktests.length} completed run${completedBacktests.length === 1 ? "" : "s"} ready for review.`
          : "Run at least one deterministic backtest before analysis.",
      status:
        completedBacktests.length > 0
          ? "complete"
          : strategies.length > 0
            ? "pending"
            : "blocked",
      statusLabel:
        completedBacktests.length > 0
          ? `${completedBacktests.length} complete`
          : "missing",
      targetScreen:
        completedBacktests.length > 0 ? "backtest-detail" : "backtest-lab",
      actionLabel:
        completedBacktests.length > 0 ? "Open detail" : "Review config",
    },
    {
      id: "provider-evidence",
      label: "Provider evidence",
      description:
        completedBacktestsWithEvidence.length > 0
          ? `${completedBacktestsWithEvidence.length} completed run${completedBacktestsWithEvidence.length === 1 ? "" : "s"} include request, input, and market-data snapshot hashes.`
          : "Provider request ID, input hash, snapshot hash, and bar count are needed for audit evidence.",
      status:
        completedBacktestsWithEvidence.length > 0
          ? missingDataBacktests.length > 0
            ? "pending"
            : "complete"
          : "blocked",
      statusLabel:
        completedBacktestsWithEvidence.length > 0
          ? missingDataBacktests.length > 0
            ? `${missingDataBacktests.length} flagged`
            : "linked"
          : "missing",
      targetScreen: "backtest-detail",
      actionLabel: "Open evidence",
    },
    {
      id: "comparison",
      label: "Comparison readiness",
      description:
        completedBacktests.length >= 2
          ? "Multiple completed runs are available for ranking."
          : completedBacktests.length === 1
            ? "One completed run is available; add another for stronger ranking."
            : "Complete a backtest before using the leaderboard.",
      status:
        completedBacktests.length >= 2
          ? "complete"
          : completedBacktests.length === 1
            ? "pending"
            : "blocked",
      statusLabel:
        completedBacktests.length >= 2
          ? "ready"
          : `${completedBacktests.length}/2 runs`,
      targetScreen: "leaderboard",
      actionLabel: "Open leaderboard",
    },
  ];
  const backtestRunReadyCount = backtestRunReadinessItems.filter(
    (item) => item.status === "complete",
  ).length;
  const nextBacktestRunItem = backtestRunReadinessItems.find(
    (item) => item.status !== "complete",
  );

  return (
    <div className="stack">
      <details className="portfolio-evidence-summary">
        <summary>
          Run readiness ({backtestRunReadyCount}/
          {backtestRunReadinessItems.length} checks clear)
        </summary>
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Backtest Run Readiness</h3>
            <p className="body-copy">
              Confirm strategy selection, job health, completed evidence, and
              comparison coverage before relying on a run.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={`${backtestRunReadyCount}/${backtestRunReadinessItems.length} ready`}
              tone={
                backtestRunReadyCount === backtestRunReadinessItems.length
                  ? "good"
                  : "neutral"
              }
            />
            <StatusChip
              label={getReadinessSummaryLabel(backtestRunReadinessItems)}
              tone={getReadinessSummaryTone(backtestRunReadinessItems)}
            />
          </div>
        </div>
        <CompactReadinessGrid
          className="backtest-run-readiness-grid"
          items={backtestRunReadinessItems}
          onNavigate={onNavigate}
        />
        <div className="backtest-run-readiness-footer">
          <span>
            {nextBacktestRunItem
              ? `Next: ${nextBacktestRunItem.label} - ${nextBacktestRunItem.statusLabel}`
              : "Backtest lab is ready for comparison review."}
          </span>
          <button
            onClick={() =>
              onNavigate(nextBacktestRunItem?.targetScreen ?? "leaderboard")
            }
            type="button"
          >
            {nextBacktestRunItem?.actionLabel ?? "Open leaderboard"}
          </button>
        </div>
      </section>
      </details>

      <section className="surface">
        <h3>Run a backtest</h3>
        <p className="body-copy">
          Choose a daily single-stock strategy and period. The app pulls stock
          and benchmark prices, calculates the result, and opens its chart when
          the run completes. Hourly and two-stock runs are unavailable.
        </p>
        {strategies.length === 0 && (
          <p
            id="backtest-run-disabled-reason"
            className="body-copy"
            role="status"
          >
            Run backtest is disabled until a supported daily single-stock
            strategy is available. Create one here:{" "}
            <button
              type="button"
              onClick={() => onNavigate("strategy-builder")}
            >
              Create strategy
            </button>
          </p>
        )}
        <form className="backtest-run-form" onSubmit={submitBacktest}>
          <div className="form-grid">
            <label>
              <span>Strategy version</span>
              <select
                required
                value={selectedStrategy?.strategyVersionId ?? ""}
                onChange={(event) => setStrategyVersionId(event.target.value)}
              >
                <option value="">Select a strategy</option>
                {strategies.map((strategy) => (
                  <option
                    key={strategy.strategyVersionId}
                    value={strategy.strategyVersionId}
                    disabled={strategy.strategyType !== "single_stock_vs_cash"}
                  >
                    {strategy.name} {strategy.version}
                    {strategy.strategyType !== "single_stock_vs_cash"
                      ? " — unsupported"
                      : ""}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>Initial capital</span>
              <input
                type="number"
                required
                min="0.01"
                step="any"
                value={capital}
                onChange={(event) => setCapital(event.target.value)}
              />
            </label>
            <label>
              <span>Start date</span>
              <input
                type="date"
                required
                value={startDate}
                onChange={(event) => setStartDate(event.target.value)}
              />
            </label>
            <label>
              <span>End date</span>
              <input
                type="date"
                required
                value={endDate}
                onChange={(event) => setEndDate(event.target.value)}
              />
            </label>
            <label>
              <span>Benchmark</span>
              <input
                required
                maxLength={10}
                value={benchmark}
                onChange={(event) => setBenchmark(event.target.value)}
              />
            </label>
            <label>
              <span>Timeframe</span>
              <input readOnly value="Daily" />
            </label>
            <label>
              <span>Adjustment</span>
              <select
                value={adjustment}
                onChange={(event) =>
                  setAdjustment(
                    event.target.value as CreateBacktestRequest["adjustment"],
                  )
                }
              >
                <option value="all">All</option>
                <option value="raw">Raw</option>
                <option value="split">Split</option>
                <option value="dividend">Dividend</option>
              </select>
            </label>
            <label>
              <span>Fees %</span>
              <input
                type="number"
                required
                min="0"
                max="100"
                step="any"
                value={fees}
                onChange={(event) => setFees(event.target.value)}
              />
            </label>
            <label>
              <span>Slippage %</span>
              <input
                type="number"
                required
                min="0"
                max="100"
                step="any"
                value={slippage}
                onChange={(event) => setSlippage(event.target.value)}
              />
            </label>
          </div>
          {strategies.length > 0 && supportedStrategies.length === 0 && (
            <p
              id="backtest-run-disabled-reason"
              className="body-copy"
              role="status"
            >
              Run backtest is disabled because none of the available strategy
              versions use the supported daily single-stock format.
            </p>
          )}
          <div className="action-row">
            <button
              type="submit"
              disabled={isSubmitting || !selectedStrategy}
              aria-describedby={
                supportedStrategies.length === 0
                  ? "backtest-run-disabled-reason"
                  : undefined
              }
            >
              {isSubmitting
                ? "Pulling prices and calculating…"
                : "Run backtest"}
            </button>
          </div>
          {(isSubmitting || submissionError) && (
            <div className="backtest-run-feedback">
              {isSubmitting && selectedStrategy && (
                <p className="body-copy" role="status" aria-live="polite">
                  Fetching daily prices for {selectedStrategy.universeSymbols[0]}{" "}
                  and {benchmark.trim().toUpperCase()} from {startDate} through{" "}
                  {endDate}. The result opens automatically when ready.
                </p>
              )}
              {submissionError && (
                <p className="error-message" role="alert">
                  {submissionError}
                </p>
              )}
            </div>
          )}
        </form>
      </section>
      <section className="surface">
        <h3>Recent backtests</h3>
        <p className="body-copy">
          Choose a run to open its price chart, raw market data, and metrics.
        </p>
        {backtests.length === 0 ? (
          <p className="body-copy">
            No backtests yet. Run one above to pull historical prices and view
            the result.
          </p>
        ) : (
        <div className="table">
          <div className="table-row table-head">
            <span>Run</span>
            <span>Status</span>
            <span>Period</span>
            <span>Total return</span>
            <span>Benchmark delta</span>
            <span>Price bars</span>
          </div>
          {backtests.map((backtest) => (
            <div className="table-row" key={backtest.id}>
              <span>
                <button
                  type="button"
                  onClick={() => {
                    onSelectBacktest(backtest.id);
                    onNavigate("backtest-detail");
                  }}
                >
                  View chart · {backtest.strategyName}
                </button>
              </span>
              <span>{backtest.status}</span>
              <span>
                {formatDate(backtest.startDate)} – {formatDate(backtest.endDate)}
              </span>
              <span>{backtest.totalReturn}</span>
              <span>{backtest.benchmarkDelta}</span>
              <span>
                {backtest.marketDataSnapshotId
                  ? `${backtest.barCount} captured`
                  : "No snapshot"}
              </span>
            </div>
          ))}
        </div>
        )}
      </section>
      <details className="portfolio-evidence-summary">
        <summary>Background job status</summary>
        <p className="body-copy">
          Backtest runs in this screen complete in the current request; this
          monitor shows their saved status and result summaries alongside
          separate queued research jobs.
        </p>
        <JobProgressSection
          accountId={accountId}
          backtests={backtests}
          isPollingProgress={isPollingProgress}
          jobs={jobs}
          progressLastUpdatedAt={progressLastUpdatedAt}
          progressPollError={progressPollError}
          token={token}
        />
      </details>
      <details className="portfolio-evidence-summary">
        <summary>Market-data and approval evidence</summary>
      <section className="surface">
        <h3>Alpaca Backtest Evidence</h3>
        <div className="table">
          <div className="table-row table-head">
            <span>Run</span>
            <span>Request</span>
            <span>Input hash</span>
            <span>Bars</span>
            <span>Decisions</span>
            <span>Costs</span>
            <span>Scope</span>
          </div>
          {backtests.map((backtest) => (
            <div className="table-row" key={`${backtest.id}-evidence`}>
              <span>{backtest.id}</span>
              <span>{backtest.requestId}</span>
              <span>{backtest.inputHash}</span>
              <span>{backtest.barCount}</span>
              <span>{backtest.decisionCounts}</span>
              <span>
                {backtest.fees} fees + {backtest.slippage} slippage
              </span>
              <span>{backtest.marketDataSeries ?? backtest.universe}</span>
            </div>
          ))}
        </div>
        <div className="data-list wide">
          {backtests.flatMap((backtest) =>
            (backtest.missingDataFlags.length > 0
              ? backtest.missingDataFlags
              : ["No missing-data flags"]
            ).map((flag) => (
              <span key={`${backtest.id}-${flag}`}>
                {backtest.id}: {flag}
              </span>
            )),
          )}
          {backtests.map((backtest) => (
            <span key={`${backtest.id}-snapshot`}>
              {backtest.id}: snapshot{" "}
              {backtest.marketDataSnapshotId ?? "missing"} · hash{" "}
              {backtest.marketDataContentHash ?? "missing"} · retained{" "}
              {backtest.marketDataRetentionDays
                ? `${backtest.marketDataRetentionDays} days`
                : "not configured"}
            </span>
          ))}
        </div>
      </section>
      <section className="surface">
        <h3>Approval Evidence</h3>
        <div className="data-list wide">
          {backtests.flatMap((backtest) => {
            const evidence = [
              ...backtest.assumptions.map(
                (item) => `${backtest.id}: assumption - ${item}`,
              ),
              ...backtest.limitations.map(
                (item) => `${backtest.id}: limitation - ${item}`,
              ),
              ...backtest.failureCases.map(
                (item) => `${backtest.id}: blocked - ${item}`,
              ),
            ];
            return evidence.length > 0
              ? evidence.map((item) => <span key={item}>{item}</span>)
              : [
                  <span key={`${backtest.id}-complete`}>
                    {backtest.id}: evidence complete
                  </span>,
                ];
          })}
        </div>
      </section>
      </details>
    </div>
  );
}

function JobProgressSection({
  accountId,
  backtests,
  isPollingProgress,
  jobs,
  progressLastUpdatedAt,
  progressPollError,
  token,
}: {
  accountId?: string;
  backtests: Backtest[];
  isPollingProgress: boolean;
  jobs: Job[];
  progressLastUpdatedAt: string;
  progressPollError: string;
  token?: string | null;
}) {
  const [jobDetail, setJobDetail] = useState<
    Awaited<ReturnType<typeof stakesApi.jobDetail>> | null
  >(null);
  const [jobDetailLoadingId, setJobDetailLoadingId] = useState("");
  const [jobDetailError, setJobDetailError] = useState("");
  const progressJobs = jobs.filter((job) =>
    /backtest|confidence|optimization/i.test(job.name),
  );
  const activeJobs = progressJobs.filter(
    (job) => job.status === "queued" || job.status === "running",
  );
  const completedJobs = progressJobs.filter(
    (job) => job.status === "completed",
  );
  const failedJobs = progressJobs.filter(
    (job) => job.status === "failed" || job.status === "cancelled",
  );
  const latestCompletedBacktest = backtests.find(
    (backtest) => backtest.status === "completed",
  );

  async function loadJobDetail(jobId: string) {
    if (!accountId) {
      setJobDetailError("Select an account before loading job details.");
      return;
    }
    setJobDetail(null);
    setJobDetailError("");
    setJobDetailLoadingId(jobId);
    try {
      setJobDetail(await stakesApi.jobDetail(accountId, jobId, token));
    } catch (error) {
      setJobDetailError(
        error instanceof Error
          ? error.message
          : "Job details could not be loaded.",
      );
    } finally {
      setJobDetailLoadingId("");
    }
  }

  return (
    <section className="surface">
      <div className="panel-heading">
        <h3>Background research jobs</h3>
        <span className="step-indicator">
          {isPollingProgress ? "Polling" : "Updated"}{" "}
          {progressLastUpdatedAt
            ? formatTime(progressLastUpdatedAt)
            : "pending"}
        </span>
      </div>
      <div className="summary-grid">
        <Metric label="Active jobs" value={String(activeJobs.length)} />
        <Metric label="Completed jobs" value={String(completedJobs.length)} />
        <Metric label="Failed jobs" value={String(failedJobs.length)} />
        <Metric
          label="Latest result"
          value={latestCompletedBacktest?.id ?? "pending"}
        />
      </div>
      {progressPollError && (
        <div className="login-error">{progressPollError}</div>
      )}
      <div className="table progress-table">
        <div className="table-row table-head">
          <span>Job</span>
          <span>Status</span>
          <span>Progress</span>
          <span>Updated</span>
          <span>Logs</span>
          <span>Result</span>
        </div>
        {progressJobs.length === 0 ? (
          <div className="table-row">
            <span>No background research jobs returned by the API</span>
            <span />
            <span />
            <span />
            <span />
            <span />
          </div>
        ) : (
          progressJobs.map((job) => (
            <div className="table-row" key={job.id}>
              <span>{job.name}</span>
              <span>
                <StatusChip
                  label={job.status}
                  tone={jobStatusTone(job.status)}
                />
              </span>
              <span>
                <span className="progress-value">{jobProgressPct(job)}%</span>
                <span className="progress-track" aria-hidden="true">
                  <span style={{ width: `${jobProgressPct(job)}%` }} />
                </span>
              </span>
              <span>{formatDate(job.updatedAt)}</span>
              <span className="job-log-cell">
                {(job.logLines ?? []).slice(-2).join(" | ") || "No logs"}
              </span>
              <span className="job-result-cell">
                {Object.entries(job.resultSummary ?? {})
                  .map(([key, value]) => `${formatJobResultKey(key)}: ${value}`)
                  .join(" | ") || "Pending"}
                <button
                  className="secondary-action"
                  disabled={!accountId || jobDetailLoadingId === job.id}
                  onClick={() => void loadJobDetail(job.id)}
                  type="button"
                >
                  {jobDetailLoadingId === job.id ? "Loading result" : "View result"}
                </button>
              </span>
            </div>
          ))
        )}
      </div>
      {jobDetailError && <div className="login-error">{jobDetailError}</div>}
      {jobDetail && (
        <details className="portfolio-evidence-summary" open>
          <summary>
            {jobDetail.name} · {jobDetail.status} · full result
          </summary>
          <pre
            style={{
              maxHeight: 360,
              overflow: "auto",
              whiteSpace: "pre-wrap",
            }}
          >
            {JSON.stringify(jobDetail.result, null, 2)}
          </pre>
        </details>
      )}
    </section>
  );
}

function parsePercent(value: string) {
  const parsed = Number(value.replace(/[+%,]/g, ""));
  return Number.isFinite(parsed) ? parsed : 0;
}

function comparisonMetric(
  comparison: StrategyComparison,
  sortBy: ComparisonSort,
) {
  if (sortBy === "confidenceScore") {
    return comparison.confidenceScore;
  }
  if (sortBy === "maxDrawdownPct") {
    return parsePercent(comparison.backtest.maxDrawdown);
  }
  if (sortBy === "turnoverPct") {
    return parsePercent(comparison.backtest.turnover);
  }
  if (sortBy === "timeInCashPct") {
    return parsePercent(comparison.backtest.timeInCash);
  }
  return parsePercent(comparison.backtest.totalReturn);
}

function LeaderboardScreen({
  backtests,
  onNavigate,
  strategies,
}: {
  backtests: Backtest[];
  onNavigate: (screen: ScreenId) => void;
  strategies: Strategy[];
}) {
  const [sortBy, setSortBy] = useState<ComparisonSort>("totalReturnPct");
  const [statusFilter, setStatusFilter] = useState<JobStatus | "all">(
    "completed",
  );
  const [minConfidenceScore, setMinConfidenceScore] = useState(40);

  const comparisons = useMemo(() => {
    const ranked = backtests
      .map((backtest) => {
        const strategy = strategies.find(
          (candidate) => candidate.strategyId === backtest.strategyId,
        );
        const confidenceScore = strategy?.latestConfidence.score ?? 0;
        const confidenceLabel = strategy?.latestConfidence.label ?? "LOW";
        return {
          rank: 1,
          backtest,
          strategy,
          confidenceScore,
          confidenceLabel,
          warnings: [
            backtest.warning,
            ...(strategy?.latestConfidence.limitations ?? []),
          ],
        };
      })
      .filter((comparison) =>
        statusFilter === "all"
          ? true
          : comparison.backtest.status === statusFilter,
      )
      .filter((comparison) => comparison.confidenceScore >= minConfidenceScore)
      .sort(
        (left, right) =>
          comparisonMetric(right, sortBy) - comparisonMetric(left, sortBy),
      );

    return ranked.map((comparison, index) => ({
      ...comparison,
      rank: index + 1,
    }));
  }, [backtests, minConfidenceScore, sortBy, statusFilter, strategies]);

  const topComparison = comparisons[0];
  const activeWarnings = comparisons.flatMap((comparison) =>
    comparison.warnings.filter(
      (warning) => warning && !/no warning|none|within/i.test(warning),
    ),
  );
  const hasEvidenceLineage = comparisons.every(
    (comparison) =>
      comparison.backtest.requestId && comparison.backtest.inputHash,
  );
  const metricLabel =
    sortBy === "totalReturnPct"
      ? "total return"
      : sortBy === "maxDrawdownPct"
        ? "drawdown"
        : sortBy === "turnoverPct"
          ? "turnover"
          : sortBy === "timeInCashPct"
            ? "cash time"
            : "confidence";
  const metricValue = topComparison
    ? sortBy === "totalReturnPct"
      ? topComparison.backtest.totalReturn
      : sortBy === "maxDrawdownPct"
        ? topComparison.backtest.maxDrawdown
        : sortBy === "turnoverPct"
          ? topComparison.backtest.turnover
          : sortBy === "timeInCashPct"
            ? topComparison.backtest.timeInCash
            : `${topComparison.confidenceScore}/100`
    : "pending";
  const leaderboardDecisionItems: WorkflowReadinessItem[] = [
    {
      id: "eligible-candidates",
      label: "Eligible candidates",
      description:
        comparisons.length > 1
          ? `${comparisons.length} strategies match the current filters.`
          : comparisons.length === 1
            ? "Only one strategy matches the current filters."
            : "No strategies match the status and confidence filters.",
      status:
        comparisons.length > 1
          ? "complete"
          : comparisons.length === 1
            ? "pending"
            : "blocked",
      statusLabel:
        comparisons.length > 1
          ? `${comparisons.length} ranked`
          : comparisons.length === 1
            ? "single option"
            : "no candidates",
      targetScreen: "backtest-lab",
      actionLabel: "Open backtests",
    },
    {
      id: "current-leader",
      label: "Current leader",
      description: topComparison
        ? `${topComparison.backtest.strategyName} ranks #1 by ${metricLabel} (${metricValue}).`
        : "Complete a matching backtest before selecting a leader.",
      status: topComparison ? "complete" : "blocked",
      statusLabel: topComparison ? "leader found" : "missing leader",
      targetScreen: "strategy-detail",
      actionLabel: "Review strategy",
    },
    {
      id: "confidence-floor",
      label: "Confidence floor",
      description: topComparison
        ? `Leader confidence is ${topComparison.confidenceScore}/100 against a ${minConfidenceScore} minimum.`
        : "No confidence evidence is available for the filtered set.",
      status: topComparison
        ? topComparison.confidenceScore >= 60
          ? "complete"
          : "pending"
        : "blocked",
      statusLabel: topComparison
        ? topComparison.confidenceScore >= 60
          ? "decision ready"
          : "needs review"
        : "no evidence",
      targetScreen: "confidence-center",
      actionLabel: "Open confidence",
    },
    {
      id: "warning-review",
      label: "Warning review",
      description:
        activeWarnings.length === 0
          ? "No active warnings are attached to the filtered comparison set."
          : `${activeWarnings.length} warning signals need review before deployment.`,
      status:
        comparisons.length === 0
          ? "blocked"
          : activeWarnings.length === 0
            ? "complete"
            : "pending",
      statusLabel:
        comparisons.length === 0
          ? "no comparisons"
          : activeWarnings.length === 0
            ? "clear"
            : `${activeWarnings.length} warnings`,
      targetScreen: "backtest-detail",
      actionLabel: "Review warnings",
    },
    {
      id: "evidence-lineage",
      label: "Evidence lineage",
      description:
        comparisons.length > 0 && hasEvidenceLineage
          ? "Every ranked result has a request id and input hash."
          : "Ranked results need request ids and input hashes for audit review.",
      status:
        comparisons.length === 0
          ? "blocked"
          : hasEvidenceLineage
            ? "complete"
            : "pending",
      statusLabel:
        comparisons.length === 0
          ? "no results"
          : hasEvidenceLineage
            ? "traceable"
            : "partial",
      targetScreen: "backtest-detail",
      actionLabel: "Open evidence",
    },
  ];
  const nextDecisionItem = leaderboardDecisionItems.find(
    (item) => item.status !== "complete",
  );

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <h3>Leaderboard Decision Aid</h3>
          <span className="step-indicator">
            {comparisons.length} matching result
            {comparisons.length === 1 ? "" : "s"}
          </span>
        </div>
        <CompactReadinessGrid
          className="leaderboard-decision-grid"
          items={leaderboardDecisionItems}
          onNavigate={onNavigate}
        />
        <div className="leaderboard-decision-footer">
          <span>
            {nextDecisionItem
              ? `Next: ${nextDecisionItem.label} - ${nextDecisionItem.statusLabel}`
              : "Filtered leaderboard is ready for deployment review."}
          </span>
          {nextDecisionItem && (
            <button
              onClick={() => onNavigate(nextDecisionItem.targetScreen)}
              type="button"
            >
              {nextDecisionItem.actionLabel}
            </button>
          )}
        </div>
      </section>
      <section className="surface">
        <h3>Comparison Controls</h3>
        <div className="form-grid">
          <label>
            <span>Sort by</span>
            <select
              value={sortBy}
              onChange={(event) =>
                setSortBy(event.target.value as ComparisonSort)
              }
            >
              <option value="totalReturnPct">Total return</option>
              <option value="maxDrawdownPct">Max drawdown</option>
              <option value="turnoverPct">Turnover</option>
              <option value="timeInCashPct">Time in cash</option>
              <option value="confidenceScore">Confidence</option>
            </select>
          </label>
          <label>
            <span>Status</span>
            <select
              value={statusFilter}
              onChange={(event) =>
                setStatusFilter(event.target.value as JobStatus | "all")
              }
            >
              <option value="completed">Completed</option>
              <option value="running">Running</option>
              <option value="all">All</option>
            </select>
          </label>
          <label>
            <span>Min confidence</span>
            <select
              value={minConfidenceScore}
              onChange={(event) =>
                setMinConfidenceScore(Number(event.target.value))
              }
            >
              <option value={0}>0</option>
              <option value={40}>40</option>
              <option value={60}>60</option>
            </select>
          </label>
        </div>
      </section>
      <section className="surface">
        <h3>Strategy Comparison</h3>
        <div className="table comparison-table">
          <div className="table-row table-head">
            <span>Rank</span>
            <span>Strategy</span>
            <span>Total return</span>
            <span>Drawdown</span>
            <span>Turnover</span>
            <span>Cash time</span>
            <span>Confidence</span>
            <span>Warnings</span>
          </div>
          {comparisons.map((comparison) => (
            <div className="table-row" key={comparison.backtest.id}>
              <span>#{comparison.rank}</span>
              <span>{comparison.backtest.strategyName}</span>
              <span>{comparison.backtest.totalReturn}</span>
              <span>{comparison.backtest.maxDrawdown}</span>
              <span>{comparison.backtest.turnover}</span>
              <span>{comparison.backtest.timeInCash}</span>
              <span>
                {comparison.confidenceLabel} {comparison.confidenceScore}/100
              </span>
              <span>{comparison.warnings[0]}</span>
            </div>
          ))}
        </div>
        <div className="data-list wide">
          {comparisons.map((comparison) => (
            <span key={`${comparison.backtest.id}-lineage`}>
              {comparison.backtest.id}: {comparison.backtest.inputHash}
            </span>
          ))}
          <span>Derived from persisted backtest summaries</span>
          <span>Confidence evidence joined by strategy version</span>
        </div>
      </section>
    </div>
  );
}

function ExecutionPreflightPanel({
  gates,
  onNavigate,
}: {
  gates: ExecutionPreflightGate[];
  onNavigate: (screen: ScreenId) => void;
}) {
  const readyCount = gates.filter((gate) => gate.status === "complete").length;
  const nextGate = gates.find((gate) => gate.status !== "complete");

  return (
    <section
      className="execution-preflight-panel"
      aria-label="Execution pre-flight"
    >
      <div className="execution-preflight-header">
        <div>
          <div className="eyebrow">Execution Pre-flight</div>
          <h3>Gate sequence before paper submission</h3>
          <p className="body-copy">
            Resolve each gate in order before approving a preview or tracking a
            submitted paper order.
          </p>
        </div>
        <div className="status-stack">
          <StatusChip
            label={`${readyCount}/${gates.length} ready`}
            tone={readyCount === gates.length ? "good" : "neutral"}
          />
          <StatusChip
            label={getReadinessSummaryLabel(gates)}
            tone={getReadinessSummaryTone(gates)}
          />
        </div>
      </div>

      <div className="execution-preflight-grid">
        {gates.map((gate, index) => (
          <button
            className={`execution-preflight-card ${gate.status}`}
            key={gate.id}
            onClick={() => onNavigate(gate.targetScreen)}
            type="button"
          >
            <span className="execution-preflight-index">{index + 1}</span>
            <div>
              <strong>{gate.label}</strong>
              <p>{gate.description}</p>
            </div>
            <StatusChip
              label={gate.statusLabel}
              tone={getReadinessTone(gate.status)}
            />
          </button>
        ))}
      </div>

      <div className="execution-preflight-actions">
        <span>
          {nextGate
            ? `Next: ${nextGate.label} - ${nextGate.statusLabel}`
            : "All gates are ready for paper execution review."}
        </span>
        {nextGate && (
          <button
            onClick={() => onNavigate(nextGate.targetScreen)}
            type="button"
          >
            {nextGate.actionLabel}
          </button>
        )}
      </div>
    </section>
  );
}

function ExecutionControlsPanel({
  connectedAccount,
  controls,
  onCancelPaperOrder,
  onPaperOrderRecoveryAction,
  onEmergencyStop,
  onManualPaperOrder,
  onReplacePaperOrder,
}: {
  connectedAccount?: ConnectedAccount;
  controls: ExecutionControls | null;
  onCancelPaperOrder: (
    paperOrderId: string,
    request: PaperOrderActionRequest,
  ) => Promise<boolean>;
  onPaperOrderRecoveryAction: (
    recoveryId: string,
    action: "retry" | "confirm" | "cancel" | "resolve",
    request: PaperOrderActionRequest,
  ) => Promise<boolean>;
  onEmergencyStop: (request: EmergencyStopRequest) => Promise<boolean>;
  onManualPaperOrder: (request: ManualPaperOrderRequest) => Promise<boolean>;
  onReplacePaperOrder: (
    paperOrderId: string,
    request: PaperOrderReplaceRequest,
  ) => Promise<boolean>;
}) {
  const [symbol, setSymbol] = useState("AAPL");
  const [side, setSide] = useState<"buy" | "sell">("buy");
  const [notional, setNotional] = useState("1000");
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [stopReason, setStopReason] = useState("");
  const [stopConfirmed, setStopConfirmed] = useState(false);
  const [message, setMessage] = useState("");

  if (!controls) {
    return (
      <section className="surface">
        <div className="panel-heading">
          <h3>Execution controls</h3>
          <StatusChip label="unavailable" tone="warn" />
        </div>
        <p>Execution controls could not be loaded for this account.</p>
      </section>
    );
  }

  const reconciliation = controls.reconciliation;
  const stopArmed = controls.killSwitch === "armed";

  async function submitManualAction(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!confirmed || !reason.trim()) return;
    if (!connectedAccount) {
      setMessage(
        "No Alpaca paper account is connected. Add, validate, and sync an Alpaca paper route before placing paper orders.",
      );
      return;
    }
    setMessage("");
    const succeeded = await onManualPaperOrder({
      environment: "paper",
      connectedFinancialAccountId: connectedAccount.id,
      symbol,
      side,
      notional: Number(notional),
      reason: reason.trim(),
      confirmed: true,
      idempotencyKey: `manual-ui-${Date.now()}`,
    });
    if (succeeded) {
      setMessage("Paper action submitted and recorded in the audit history.");
      setConfirmed(false);
    }
  }

  async function updateStop() {
    if (!stopConfirmed || !stopReason.trim()) return;
    setMessage("");
    const succeeded = await onEmergencyStop({
      armed: !stopArmed,
      reason: stopReason.trim(),
      confirmed: true,
    });
    if (succeeded) {
      setMessage(
        stopArmed ? "Emergency stop released." : "Emergency stop armed.",
      );
      setStopConfirmed(false);
    }
  }

  return (
    <section className="surface">
      <div className="panel-heading">
        <div>
          <h3>Execution controls</h3>
          <p>
            Manual actions are paper-only and require a reason and confirmation.
          </p>
        </div>
        <StatusChip label={controls.liveExecutionLabel} tone="warn" />
      </div>
      <div className="summary-grid execution-mini-metrics">
        <Metric label="Environment" value={controls.selectedEnvironment} />
        <Metric
          label="Automated orders"
          value={controls.automatedOrdersEnabled ? "enabled" : "stopped"}
        />
        <Metric label="Emergency stop" value={controls.killSwitch} />
        <Metric label="Reconciliation" value={reconciliation.status} />
      </div>
      <div className="two-column execution-grid">
        <div>
          <h4>Reconciliation blockers</h4>
          {reconciliation.reasonCodes.length === 0 ? (
            <p>Orders and positions are reconciled.</p>
          ) : (
            <div className="status-stack">
              {reconciliation.reasonCodes.map((code) => (
                <StatusChip key={code} label={code} tone="warn" />
              ))}
            </div>
          )}
          <p>
            {reconciliation.missingOrderCount} missing,{" "}
            {reconciliation.staleOrderCount} stale,{" "}
            {reconciliation.rejectedOrderCount} rejected,{" "}
            {reconciliation.mismatchedOrderCount} mismatched orders.
          </p>
          <p>
            Positions: {reconciliation.missingPositionCount} missing,{" "}
            {reconciliation.stalePositionCount} stale,{" "}
            {reconciliation.mismatchedPositionCount} mismatched.
          </p>
          <div className="status-stack">
            {reconciliation.positions.map((position) => (
              <span
                key={`${position.connectedFinancialAccountId}-${position.symbol}`}
              >
                {position.symbol}: {position.reconciliationStatus} (
                {position.quantity ?? "n/a"} /{" "}
                {position.expectedQuantity ?? "n/a"})
              </span>
            ))}
          </div>
          {reconciliation.orders.length > 0 && (
            <div className="status-stack">
              <h4>Paper order actions</h4>
              {reconciliation.orders.map((order) => {
                const active = ["accepted", "partially_filled"].includes(
                  order.status,
                );
                return (
                  <div key={order.paperOrderId} className="action-row">
                    <span>
                      {order.symbol} {order.side} {order.status} ·{" "}
                      {order.reconciliationStatus}
                    </span>
                    {active && (
                      <>
                        <button
                          disabled={!confirmed || !reason.trim() || stopArmed}
                          onClick={async () => {
                            setMessage("");
                            const succeeded = await onCancelPaperOrder(
                              order.paperOrderId,
                              {
                                reason: reason.trim(),
                                confirmed: true,
                                idempotencyKey: `cancel-ui-${order.paperOrderId}-${Date.now()}`,
                              },
                            );
                            if (succeeded) {
                              setMessage("Paper order cancelled and audited.");
                              setConfirmed(false);
                            }
                          }}
                          type="button"
                        >
                          Cancel
                        </button>
                        <button
                          disabled={!confirmed || !reason.trim() || stopArmed}
                          onClick={async () => {
                            setMessage("");
                            const succeeded = await onReplacePaperOrder(
                              order.paperOrderId,
                              {
                                symbol,
                                side,
                                notional: Number(notional),
                                reason: reason.trim(),
                                confirmed: true,
                                idempotencyKey: `replace-ui-${order.paperOrderId}-${Date.now()}`,
                              },
                            );
                            if (succeeded) {
                              setMessage("Paper order replaced and audited.");
                              setConfirmed(false);
                            }
                          }}
                          type="button"
                        >
                          Replace
                        </button>
                      </>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          {reconciliation.recoveries.length > 0 && (
            <div className="status-stack">
              <h4>Paper-order recovery</h4>
              {reconciliation.recoveries.map((recovery) => {
                const actionable = recovery.status === "open";
                const runRecoveryAction = async (
                  action: "retry" | "confirm" | "cancel" | "resolve",
                ) => {
                  if (!confirmed || !reason.trim() || stopArmed) return;
                  setMessage("");
                  const succeeded = await onPaperOrderRecoveryAction(
                    recovery.recoveryId,
                    action,
                    {
                      reason: reason.trim(),
                      confirmed: true,
                      idempotencyKey: `${action}-recovery-ui-${recovery.recoveryId}-${Date.now()}`,
                    },
                  );
                  if (succeeded) {
                    setMessage(`Paper-order recovery ${action} submitted.`);
                    setConfirmed(false);
                  }
                };
                return (
                  <div key={recovery.recoveryId} className="action-row">
                    <span>
                      {recovery.clientOrderId} · {recovery.status} ·{" "}
                      {recovery.failureReason}
                    </span>
                    {actionable && (
                      <>
                        <button
                          disabled={!confirmed || !reason.trim() || stopArmed}
                          onClick={() => runRecoveryAction("retry")}
                          type="button"
                        >
                          Retry reconciliation
                        </button>
                        <button
                          disabled={!confirmed || !reason.trim() || stopArmed}
                          onClick={() => runRecoveryAction("confirm")}
                          type="button"
                        >
                          Confirm
                        </button>
                        <button
                          disabled={!confirmed || !reason.trim() || stopArmed}
                          onClick={() => runRecoveryAction("cancel")}
                          type="button"
                        >
                          Cancel provider order
                        </button>
                        <button
                          disabled={!confirmed || !reason.trim() || stopArmed}
                          onClick={() => runRecoveryAction("resolve")}
                          type="button"
                        >
                          Resolve
                        </button>
                      </>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
        <form className="form-grid" onSubmit={submitManualAction}>
          <h4>Confirmed paper action</h4>
          <label>
            Symbol
            <input
              value={symbol}
              onChange={(event) => setSymbol(event.target.value)}
            />
          </label>
          <label>
            Side
            <select
              value={side}
              onChange={(event) =>
                setSide(event.target.value as "buy" | "sell")
              }
            >
              <option value="buy">Buy</option>
              <option value="sell">Sell</option>
            </select>
          </label>
          <label>
            Notional
            <input
              min="0.01"
              step="0.01"
              type="number"
              value={notional}
              onChange={(event) => setNotional(event.target.value)}
            />
          </label>
          <label>
            Reason
            <textarea
              required
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          <label>
            <input
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
              type="checkbox"
            />
            I confirm this paper action.
          </label>
          <button
            disabled={!confirmed || !reason.trim() || stopArmed}
            type="submit"
          >
            Submit paper action
          </button>
        </form>
      </div>
      <div className="action-row">
        <input
          aria-label="Emergency stop reason"
          placeholder="Emergency stop reason"
          value={stopReason}
          onChange={(event) => setStopReason(event.target.value)}
        />
        <label>
          <input
            checked={stopConfirmed}
            onChange={(event) => setStopConfirmed(event.target.checked)}
            type="checkbox"
          />
          Confirm stop change
        </label>
        <button
          className="secondary-action"
          disabled={!stopConfirmed || !stopReason.trim()}
          onClick={updateStop}
          type="button"
        >
          {stopArmed ? "Release emergency stop" : "Arm emergency stop"}
        </button>
      </div>
      {message && <p>{message}</p>}
    </section>
  );
}

function ExecutionManagementScreen({
  connectedAccount,
  executionControls,
  onCancelPaperOrder,
  onPaperOrderRecoveryAction,
  onEmergencyStop,
  onManualPaperOrder,
  onReplacePaperOrder,
  deployments,
  onNavigate,
  profile,
  strategy,
}: {
  connectedAccount?: ConnectedAccount;
  executionControls: ExecutionControls | null;
  onCancelPaperOrder: (
    paperOrderId: string,
    request: PaperOrderActionRequest,
  ) => Promise<boolean>;
  onPaperOrderRecoveryAction: (
    recoveryId: string,
    action: "retry" | "confirm" | "cancel" | "resolve",
    request: PaperOrderActionRequest,
  ) => Promise<boolean>;
  onEmergencyStop: (request: EmergencyStopRequest) => Promise<boolean>;
  onManualPaperOrder: (request: ManualPaperOrderRequest) => Promise<boolean>;
  onReplacePaperOrder: (
    paperOrderId: string,
    request: PaperOrderReplaceRequest,
  ) => Promise<boolean>;
  deployments: Deployment[];
  onNavigate: (screen: ScreenId) => void;
  profile: UserProfile;
  strategy?: Strategy;
}) {
  const allOrders = deployments.flatMap((deployment) =>
    deployment.paperOrders.map((order) => ({
      ...order,
      deploymentId: deployment.id,
      strategyName: deployment.strategyName,
    })),
  );
  const selectedDeployment = deployments[0];
  const selectedOrder = allOrders[0];
  const decision =
    strategy && connectedAccount
      ? buildDecisionSummary(strategy, connectedAccount)
      : undefined;
  const previewApproved =
    selectedDeployment?.previewStatus === "approved" ||
    Boolean(decision?.orderIntentAllowed);
  const previewStatus =
    selectedDeployment?.previewStatus ??
    (previewApproved ? "approved" : "rejected");
  const previewSide =
    selectedDeployment?.previewSide ??
    (decision?.action === "BUY" ? "buy" : decision ? "sell" : "none");
  const filledOrders = allOrders.filter((order) => order.status === "filled");
  const blockedPreviews = deployments.filter(
    (deployment) => deployment.previewStatus === "rejected",
  );
  const approvalComplete = Boolean(selectedDeployment?.approvedByUserId);
  const executionGateItems: ExecutionPreflightGate[] = [
    {
      id: "account",
      label: "Account route",
      description: connectedAccount
        ? `${connectedAccount.nickname} has synced balances for execution review.`
        : "Select and sync a broker route before previewing orders.",
      status: connectedAccount ? "complete" : "blocked",
      statusLabel: connectedAccount ? "synced" : "missing",
      targetScreen: "connected-accounts",
      actionLabel: "Review account",
    },
    {
      id: "strategy",
      label: "Strategy decision",
      description: strategy
        ? `${strategy.name} has a decision run and confidence snapshot.`
        : "Choose a strategy before building an order preview.",
      status: strategy ? "complete" : "blocked",
      statusLabel: strategy ? "selected" : "missing",
      targetScreen: "strategy-builder",
      actionLabel: "Review strategy",
    },
    {
      id: "preview",
      label: "Order preview",
      description: previewApproved
        ? "Risk gates passed and the preview is ready for approval."
        : selectedDeployment?.rejectionReasons.join(", ") ||
          "Run the preview and resolve any blocking gate reason.",
      status: previewApproved ? "complete" : "blocked",
      statusLabel: previewApproved ? "approved" : "blocked",
      targetScreen: "order-preview",
      actionLabel: "Open preview",
    },
    {
      id: "approval",
      label: "Human approval",
      description: approvalComplete
        ? `Approved by ${selectedDeployment?.approvedByUserId}.`
        : previewApproved
          ? "A user approval is still required before paper submission."
          : "Approval unlocks only after the preview passes.",
      status: approvalComplete
        ? "complete"
        : previewApproved
          ? "pending"
          : "blocked",
      statusLabel: approvalComplete
        ? "approved"
        : previewApproved
          ? "waiting"
          : "locked",
      targetScreen: "order-approval",
      actionLabel: "Open approval",
    },
    {
      id: "submission",
      label: "Paper submission",
      description:
        allOrders.length > 0
          ? `${allOrders.length} paper order${allOrders.length === 1 ? "" : "s"} recorded.`
          : approvalComplete
            ? "Submit the approved preview, then track reconciliation."
            : "Paper submission remains locked until approval completes.",
      status:
        allOrders.length > 0
          ? "complete"
          : approvalComplete
            ? "pending"
            : "blocked",
      statusLabel: allOrders.length > 0 ? "submitted" : "not submitted",
      targetScreen: "paper-orders",
      actionLabel: "View orders",
    },
  ];
  const [activeExecutionView, setActiveExecutionView] = useState<
    "overview" | "orders" | "lineage"
  >("overview");

  return (
    <div className="stack">
      <div className="summary-grid execution-summary">
        <Metric label="Deployments" value={String(deployments.length)} />
        <Metric
          label="Blocked previews"
          value={String(blockedPreviews.length)}
        />
        <Metric label="Paper orders" value={String(allOrders.length)} />
        <Metric label="Filled" value={String(filledOrders.length)} />
      </div>

      <section className="workspace-hero" aria-label="Execution overview">
        <div className="workspace-hero-copy">
          <span>Execution workspace</span>
          <strong>
            {selectedDeployment
              ? selectedDeployment.strategyName
              : (strategy?.name ?? "No deployment selected")}
          </strong>
          <p>
            Deployment status, preview gates, approval lineage, and submitted
            paper orders are consolidated into one execution view.
          </p>
          <div className="status-stack">
            <StatusChip
              label={selectedDeployment?.status ?? "ready"}
              tone={
                selectedDeployment?.status === "running" ? "good" : "neutral"
              }
            />
            <StatusChip
              label={previewStatus}
              tone={previewApproved ? "good" : "warn"}
            />
            <StatusChip label={connectedAccount?.nickname ?? "No account"} />
          </div>
        </div>
        <div className="workspace-metadata-grid">
          <Metric
            label="Allocation"
            value={selectedDeployment?.allocation ?? "n/a"}
          />
          <Metric label="Drift" value={selectedDeployment?.drift ?? "n/a"} />
          <Metric
            label="Next run"
            value={selectedDeployment?.nextRun ?? "n/a"}
          />
          <Metric
            label="Mode"
            value={
              selectedDeployment
                ? formatDeploymentMode(selectedDeployment.mode)
                : "n/a"
            }
          />
          <Metric
            label="Schedule"
            value={selectedDeployment?.schedule ?? "n/a"}
          />
          <Metric
            label="Order cap"
            value={
              selectedDeployment
                ? formatDeploymentCap(selectedDeployment)
                : "n/a"
            }
          />
        </div>
      </section>

      <ExecutionPreflightPanel
        gates={executionGateItems}
        onNavigate={onNavigate}
      />

      <ExecutionControlsPanel
        connectedAccount={connectedAccount}
        controls={executionControls}
        onCancelPaperOrder={onCancelPaperOrder}
        onPaperOrderRecoveryAction={onPaperOrderRecoveryAction}
        onEmergencyStop={onEmergencyStop}
        onManualPaperOrder={onManualPaperOrder}
        onReplacePaperOrder={onReplacePaperOrder}
      />

      <TaskViewTabs
        activeId={activeExecutionView}
        onChange={(view) =>
          setActiveExecutionView(view as typeof activeExecutionView)
        }
        tabs={[
          {
            id: "overview",
            label: "Overview",
            description: "Deployment and approval",
            badge: `${deployments.length}`,
          },
          {
            id: "orders",
            label: "Orders",
            description: "Submitted paper orders",
            badge: `${allOrders.length}`,
          },
          {
            id: "lineage",
            label: "Lineage",
            description: "Selected order trace",
          },
        ]}
      />

      {activeExecutionView === "overview" && (
        <div className="two-column execution-grid">
          <section className="surface">
            <div className="panel-heading">
              <h3>Deployment Runs</h3>
              <span className="step-indicator">
                {deployments.length} active
              </span>
            </div>
            {deployments.length === 0 ? (
              <EmptyState label="No paper deployments for this account." />
            ) : (
              <div className="table deployment-table">
                <div className="table-row table-head">
                  <span>Strategy</span>
                  <span>Account</span>
                  <span>Mode</span>
                  <span>Schedule</span>
                  <span>Cap</span>
                  <span>Status</span>
                  <span>Next run</span>
                </div>
                {deployments.map((deployment) => (
                  <div className="table-row" key={deployment.id}>
                    <span>
                      {deployment.strategyName} {deployment.strategyVersion}
                    </span>
                    <span>{deployment.connectedAccountName}</span>
                    <span>{formatDeploymentMode(deployment.mode)}</span>
                    <span>{deployment.schedule}</span>
                    <span>{formatDeploymentCap(deployment)}</span>
                    <span>{deployment.status}</span>
                    <span>{deployment.nextRun}</span>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="surface">
            <div className="panel-heading">
              <h3>Preview & Approval</h3>
              <span className="step-indicator">{previewSide}</span>
            </div>
            <div className="summary-grid execution-mini-metrics">
              <Metric
                label="Preview"
                value={
                  <StatusChip
                    label={previewStatus}
                    tone={previewApproved ? "good" : "warn"}
                  />
                }
              />
              <Metric label="Side" value={previewSide} />
              <Metric
                label="Cash after"
                value={selectedDeployment?.projectedCashAllocation ?? "n/a"}
              />
              <Metric
                label="Gates"
                value={selectedDeployment?.gateSummary ?? "n/a"}
              />
            </div>
            <dl className="definition-list">
              <div>
                <dt>Preview ID</dt>
                <dd>
                  {strategy
                    ? `prev-${strategy.strategyVersionId}`
                    : "No preview"}
                </dd>
              </div>
              <div>
                <dt>Decision run ID</dt>
                <dd>
                  {strategy
                    ? `dec-${strategy.strategyVersionId}`
                    : "No decision"}
                </dd>
              </div>
              <div>
                <dt>Approver</dt>
                <dd>
                  {profile.displayName} ({profile.userId})
                </dd>
              </div>
              <div>
                <dt>Gate reasons</dt>
                <dd className="status-stack">
                  {(selectedDeployment?.rejectionReasons.length
                    ? selectedDeployment.rejectionReasons
                    : ["No blocking reasons"]
                  ).map((reason) => (
                    <StatusChip
                      key={reason}
                      label={reason}
                      tone={reason === "No blocking reasons" ? "good" : "warn"}
                    />
                  ))}
                </dd>
              </div>
            </dl>
            <div className="action-row">
              <button disabled={!previewApproved} type="button">
                Approve and submit
              </button>
              <button type="button">Refresh preview</button>
              <button
                className="secondary-action"
                onClick={() => onNavigate("order-preview")}
                type="button"
              >
                View preview
              </button>
              <button
                className="secondary-action"
                onClick={() => onNavigate("order-approval")}
                type="button"
              >
                Open approval
              </button>
            </div>
          </section>
        </div>
      )}

      {activeExecutionView === "orders" && (
        <section className="surface">
          <div className="panel-heading">
            <h3>Paper Orders</h3>
            <span className="step-indicator">{allOrders.length} orders</span>
          </div>
          {allOrders.length === 0 ? (
            <EmptyState label="No paper orders submitted yet." />
          ) : (
            <div className="table paper-orders-table">
              <div className="table-row table-head">
                <span>Client order ID</span>
                <span>Symbol</span>
                <span>Side</span>
                <span>Notional</span>
                <span>Status</span>
                <span>Filled qty</span>
                <span>Avg fill price</span>
                <span>Approver</span>
                <span>Reconciled</span>
              </div>
              {allOrders.map((order) => (
                <div className="table-row" key={order.clientOrderId}>
                  <span>{order.clientOrderId}</span>
                  <span>{order.symbol}</span>
                  <span>{order.side}</span>
                  <span>{order.notional}</span>
                  <span>
                    <StatusChip
                      label={order.status}
                      tone={
                        order.status === "filled"
                          ? "good"
                          : order.status === "rejected"
                            ? "danger"
                            : order.status === "cancelled"
                            ? "warn"
                            : "neutral"
                      }
                    />
                  </span>
                  <span>{order.filledQuantity}</span>
                  <span>{order.averageFillPrice}</span>
                  <span>{order.approverUserId}</span>
                  <span>{order.reconciledAt ?? "pending"}</span>
                </div>
              ))}
            </div>
          )}
          <div className="action-row">
            <button
              className="secondary-action"
              onClick={() => onNavigate("paper-orders")}
              type="button"
            >
              View orders list
            </button>
            <button
              className="secondary-action"
              disabled={!selectedOrder}
              onClick={() => onNavigate("paper-order-detail")}
              type="button"
            >
              View order detail
            </button>
          </div>
        </section>
      )}

      {activeExecutionView === "lineage" &&
        (selectedOrder ? (
          <section className="surface">
            <div className="panel-heading">
              <h3>Selected Order Lineage</h3>
              <span className="step-indicator">{selectedOrder.status}</span>
            </div>
            <dl className="definition-list">
              <div>
                <dt>Deployment</dt>
                <dd>{selectedOrder.deploymentId}</dd>
              </div>
              <div>
                <dt>Strategy</dt>
                <dd>{selectedOrder.strategyName}</dd>
              </div>
              <div>
                <dt>Client order ID</dt>
                <dd>{selectedOrder.clientOrderId}</dd>
              </div>
              <div>
                <dt>Fill</dt>
                <dd>
                  {selectedOrder.filledQuantity} at{" "}
                  {selectedOrder.averageFillPrice}
                </dd>
              </div>
              <div>
                <dt>Reconciliation</dt>
                <dd>{selectedOrder.reconciledAt ?? "pending"}</dd>
              </div>
            </dl>
          </section>
        ) : (
          <EmptyState label="No order lineage is available yet." />
        ))}
    </div>
  );
}

function PaperDeploymentsScreen({
  automationCycles,
  hasMoreAutomationCycles,
  deployments,
  isLoadingMoreAutomationCycles,
  onLoadMoreAutomationCycles,
  onNavigate,
}: {
  automationCycles: AutomationCycle[];
  hasMoreAutomationCycles: boolean;
  deployments: Deployment[];
  isLoadingMoreAutomationCycles: boolean;
  onLoadMoreAutomationCycles: () => void;
  onNavigate: (screen: ScreenId) => void;
}) {
  if (deployments.length === 0) {
    return <EmptyState label="No paper deployments for this account." />;
  }

  const activeDeployments = deployments.filter(
    (deployment) => deployment.status === "running",
  );
  const pausedDeployments = deployments.filter(
    (deployment) => deployment.status === "paused",
  );
  const approvedPreviews = deployments.filter(
    (deployment) => deployment.previewStatus === "approved",
  );
  const approvedDeployments = deployments.filter((deployment) =>
    Boolean(deployment.approvedByUserId),
  );
  const submittedOrders = deployments.flatMap((deployment) =>
    deployment.paperOrders.map((order) => ({
      ...order,
      deploymentId: deployment.id,
    })),
  );
  const unreconciledOrders = submittedOrders.filter(
    (order) => !order.reconciledAt,
  );
  const runnableDeployment = activeDeployments[0] ?? deployments[0];
  const hasOrderCaps = deployments.every(
    (deployment) =>
      deployment.caps.maxNotionalPerOrder > 0 &&
      deployment.caps.maxDailyNotional > 0 &&
      deployment.caps.maxDailyOrders > 0,
  );
  const deploymentReadinessItems: WorkflowReadinessItem[] = [
    {
      id: "run-schedule",
      label: "Run schedule",
      description:
        activeDeployments.length > 0
          ? `${activeDeployments.length} deployment${activeDeployments.length === 1 ? "" : "s"} running; next run ${runnableDeployment.nextRun}.`
          : pausedDeployments.length > 0
            ? "A deployment is paused and cannot run until resumed."
            : "Deployment is configured but not running yet.",
      status:
        activeDeployments.length > 0
          ? "complete"
          : pausedDeployments.length > 0
            ? "blocked"
            : "pending",
      statusLabel:
        activeDeployments.length > 0
          ? "scheduled"
          : pausedDeployments.length > 0
            ? "paused"
            : "ready",
      targetScreen: "paper-deployments",
      actionLabel: "Review runs",
    },
    {
      id: "account-caps",
      label: "Account and caps",
      description: hasOrderCaps
        ? `${runnableDeployment.connectedAccountName} has ${formatDeploymentCap(runnableDeployment)} caps.`
        : "Set per-order, daily notional, and daily order caps before running.",
      status: hasOrderCaps ? "complete" : "blocked",
      statusLabel: hasOrderCaps ? "capped" : "missing caps",
      targetScreen: "connected-accounts",
      actionLabel: "Review account",
    },
    {
      id: "preview-gates",
      label: "Preview gates",
      description:
        approvedPreviews.length === deployments.length
          ? "Every deployment has an approved order preview."
          : deployments
              .flatMap((deployment) => deployment.rejectionReasons)
              .join(", ") || "Run a preview before the deployment can submit.",
      status:
        approvedPreviews.length === deployments.length
          ? "complete"
          : approvedPreviews.length > 0
            ? "pending"
            : "blocked",
      statusLabel:
        approvedPreviews.length === deployments.length
          ? "approved"
          : approvedPreviews.length > 0
            ? "partial"
            : "blocked",
      targetScreen: "order-preview",
      actionLabel: "Open preview",
    },
    {
      id: "approval-lineage",
      label: "Approval lineage",
      description:
        approvedDeployments.length === deployments.length
          ? "Every deployment has a recorded human approver."
          : approvedPreviews.length > 0
            ? "Preview approval exists, but human approval is still incomplete."
            : "Human approval unlocks only after a preview passes.",
      status:
        approvedDeployments.length === deployments.length
          ? "complete"
          : approvedPreviews.length > 0
            ? "pending"
            : "blocked",
      statusLabel:
        approvedDeployments.length === deployments.length
          ? "approved"
          : approvedPreviews.length > 0
            ? "waiting"
            : "locked",
      targetScreen: "order-approval",
      actionLabel: "Open approval",
    },
    {
      id: "order-reconciliation",
      label: "Order reconciliation",
      description:
        submittedOrders.length === 0
          ? "No paper orders have been submitted from the deployment."
          : unreconciledOrders.length === 0
            ? `${submittedOrders.length} paper order${submittedOrders.length === 1 ? "" : "s"} reconciled.`
            : `${unreconciledOrders.length} submitted order${unreconciledOrders.length === 1 ? "" : "s"} still pending reconciliation.`,
      status:
        submittedOrders.length === 0
          ? approvedDeployments.length > 0
            ? "pending"
            : "blocked"
          : unreconciledOrders.length === 0
            ? "complete"
            : "pending",
      statusLabel:
        submittedOrders.length === 0
          ? "not submitted"
          : unreconciledOrders.length === 0
            ? "reconciled"
            : "pending",
      targetScreen: "paper-orders",
      actionLabel: "View orders",
    },
  ];
  const nextDeploymentItem = deploymentReadinessItems.find(
    (item) => item.status !== "complete",
  );
  const cycleDetail = (value: Record<string, unknown>, key: string) => {
    const detail = value[key];
    return typeof detail === "string" ? detail : "";
  };

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <h3>Paper Deployment Run Readiness</h3>
          <span className="step-indicator">
            {activeDeployments.length}/{deployments.length} running
          </span>
        </div>
        <CompactReadinessGrid
          className="deployment-readiness-grid"
          items={deploymentReadinessItems}
          onNavigate={onNavigate}
        />
        <div className="deployment-readiness-footer">
          <span>
            {nextDeploymentItem
              ? `Next: ${nextDeploymentItem.label} - ${nextDeploymentItem.statusLabel}`
              : "Paper deployment is ready for the next scheduled run."}
          </span>
          {nextDeploymentItem && (
            <button
              onClick={() => onNavigate(nextDeploymentItem.targetScreen)}
              type="button"
            >
              {nextDeploymentItem.actionLabel}
            </button>
          )}
        </div>
      </section>
      <section className="surface">
        <div className="panel-heading">
          <h3>Scheduled Strategy Cycles</h3>
          <span className="step-indicator">
            {automationCycles.length} shown
          </span>
        </div>
        {automationCycles.length === 0 ? (
          <EmptyState label="No scheduled cycles have been recorded yet." />
        ) : (
          <>
            <div className="table">
              <div className="table-row table-head">
                <span>Window</span>
                <span>Schedule</span>
                <span>Mode</span>
                <span>Status</span>
                <span>Attempt</span>
                <span>Decision</span>
                <span>Action</span>
                <span>Result</span>
              </div>
              {automationCycles.map((cycle) => (
                <div className="table-row" key={cycle.id}>
                  <span>{cycle.tickWindow}</span>
                  <span>{cycle.schedule}</span>
                  <span>{formatDeploymentMode(cycle.mode)}</span>
                  <span>
                    <StatusChip
                      label={cycle.status}
                      tone={
                        cycle.status === "completed"
                          ? "good"
                          : cycle.status === "failed"
                            ? "danger"
                            : cycle.status === "skipped"
                            ? "warn"
                            : "neutral"
                      }
                    />
                  </span>
                  <span>{cycle.attempt}</span>
                  <span>{cycleDetail(cycle.decision, "status")}</span>
                  <span>{cycleDetail(cycle.action, "status")}</span>
                  <span>
                    {cycleDetail(cycle.result, "error_code") ||
                      cycleDetail(cycle.result, "reason") ||
                      cycleDetail(cycle.result, "status") ||
                      cycleDetail(cycle.result, "error_type") ||
                      cycleDetail(cycle.result, "error") ||
                      "-"}
                  </span>
                </div>
              ))}
            </div>
            <div className="deployment-readiness-footer">
              <span>
                {automationCycleHistoryStatus(hasMoreAutomationCycles)}
              </span>
              {hasMoreAutomationCycles && (
                <button
                  disabled={isLoadingMoreAutomationCycles}
                  onClick={onLoadMoreAutomationCycles}
                  type="button"
                >
                  {isLoadingMoreAutomationCycles
                    ? "Loading older cycles..."
                    : "Load older cycles"}
                </button>
              )}
            </div>
          </>
        )}
      </section>
      <section className="surface">
        <h3>Paper Deployment Runs</h3>
        <div className="table deployment-table">
          <div className="table-row table-head">
            <span>Strategy</span>
            <span>Account</span>
            <span>Mode</span>
            <span>Schedule</span>
            <span>Cap</span>
            <span>Status</span>
            <span>Next run</span>
          </div>
          {deployments.map((deployment) => (
            <div className="table-row" key={deployment.id}>
              <span>
                {deployment.strategyName} {deployment.strategyVersion}
              </span>
              <span>{deployment.connectedAccountName}</span>
              <span>{formatDeploymentMode(deployment.mode)}</span>
              <span>{deployment.schedule}</span>
              <span>{formatDeploymentCap(deployment)}</span>
              <span>{deployment.status}</span>
              <span>{deployment.nextRun}</span>
            </div>
          ))}
        </div>
      </section>
      <section className="surface">
        <h3>Order Preview Risk Gates</h3>
        <div className="table">
          <div className="table-row table-head">
            <span>Strategy</span>
            <span>Preview</span>
            <span>Side</span>
            <span>Cash impact</span>
            <span>Cash after</span>
            <span>Gates</span>
          </div>
          {deployments.map((deployment) => (
            <div className="table-row" key={`${deployment.id}-preview`}>
              <span>{deployment.strategyName}</span>
              <span>
                <StatusChip
                  label={deployment.previewStatus}
                  tone={
                    deployment.previewStatus === "approved" ? "good" : "warn"
                  }
                />
              </span>
              <span>{deployment.previewSide}</span>
              <span>{deployment.estimatedCashImpact}</span>
              <span>{deployment.projectedCashAllocation}</span>
              <span>{deployment.gateSummary}</span>
            </div>
          ))}
        </div>
        <div className="data-list wide">
          {deployments.flatMap((deployment) =>
            deployment.rejectionReasons.map((reason) => (
              <span key={`${deployment.id}-${reason}`}>{reason}</span>
            )),
          )}
          <span>No order submitted from preview</span>
        </div>
      </section>
      <section className="surface">
        <h3>Paper Orders</h3>
        {deployments.every(
          (deployment) => deployment.paperOrders.length === 0,
        ) ? (
          <EmptyState label="No paper orders submitted yet." />
        ) : (
          <div className="table paper-orders-table">
            <div className="table-row table-head">
              <span>Client order ID</span>
              <span>Symbol</span>
              <span>Side</span>
              <span>Notional</span>
              <span>Status</span>
              <span>Filled qty</span>
              <span>Avg fill price</span>
              <span>Approver</span>
              <span>Reconciled</span>
            </div>
            {deployments.flatMap((deployment) =>
              deployment.paperOrders.map((order) => (
                <div
                  className="table-row"
                  key={`${deployment.id}-${order.clientOrderId}`}
                >
                  <span>{order.clientOrderId}</span>
                  <span>{order.symbol}</span>
                  <span>{order.side}</span>
                  <span>{order.notional}</span>
                  <span>
                    <StatusChip
                      label={order.status}
                      tone={
                        order.status === "filled"
                          ? "good"
                          : order.status === "rejected"
                            ? "danger"
                            : order.status === "cancelled"
                            ? "warn"
                            : "neutral"
                      }
                    />
                  </span>
                  <span>{order.filledQuantity}</span>
                  <span>{order.averageFillPrice}</span>
                  <span>{order.approverUserId}</span>
                  <span>{order.reconciledAt ?? "pending"}</span>
                </div>
              )),
            )}
          </div>
        )}
        <div className="data-list wide">
          <span>Deterministic client_order_id from preview_id</span>
          <span>Linked to decision, confidence, risk gate, approval</span>
        </div>
      </section>
    </div>
  );
}

function AuditHealthScreen({
  account,
  auditEvents,
  jobs,
}: {
  account?: PlatformAccountView;
  auditEvents: AuditEvent[];
  jobs: Job[];
}) {
  const blockedAuditEvents = auditEvents.filter(
    (event) => event.outcome === "blocked",
  );
  const failedAuditEvents = auditEvents.filter(
    (event) => event.outcome === "failed",
  );
  const auditEventsWithEvidence = auditEvents.filter(
    (event) => Boolean(event.requestId) || event.reasonCodes.length > 0,
  );
  const failedJobs = jobs.filter((job) => job.status === "failed");
  const auditHealthItems: Array<{
    id: string;
    label: string;
    description: string;
    status: WorkflowReadinessItem["status"];
    statusLabel: string;
  }> = [
    {
      id: "coverage",
      label: "Audit coverage",
      description:
        auditEvents.length > 0
          ? `${auditEvents.length} audit event${auditEvents.length === 1 ? "" : "s"} are available for this account.`
          : "No audit events are available for this account yet.",
      status: auditEvents.length > 0 ? "complete" : "pending",
      statusLabel: auditEvents.length > 0 ? "recorded" : "missing",
    },
    {
      id: "outcomes",
      label: "Blocked or failed events",
      description:
        blockedAuditEvents.length + failedAuditEvents.length > 0
          ? `${blockedAuditEvents.length} blocked and ${failedAuditEvents.length} failed audit event${blockedAuditEvents.length + failedAuditEvents.length === 1 ? "" : "s"} need review.`
          : "No blocked or failed audit events are visible.",
      status:
        blockedAuditEvents.length + failedAuditEvents.length > 0
          ? "blocked"
          : "complete",
      statusLabel:
        blockedAuditEvents.length + failedAuditEvents.length > 0
          ? "review"
          : "clear",
    },
    {
      id: "evidence",
      label: "Evidence references",
      description:
        auditEvents.length > 0
          ? `${auditEventsWithEvidence.length} of ${auditEvents.length} events include request IDs or reason codes.`
          : "Evidence references appear after audit events are recorded.",
      status:
        auditEvents.length > 0 &&
        auditEventsWithEvidence.length === auditEvents.length
          ? "complete"
          : "pending",
      statusLabel:
        auditEvents.length > 0
          ? `${auditEventsWithEvidence.length}/${auditEvents.length}`
          : "none",
    },
    {
      id: "jobs",
      label: "Job health",
      description:
        failedJobs.length > 0
          ? `${failedJobs.length} failed job${failedJobs.length === 1 ? "" : "s"} require follow-up.`
          : "No failed jobs are visible for this account.",
      status: failedJobs.length > 0 ? "error" : "complete",
      statusLabel:
        failedJobs.length > 0 ? `${failedJobs.length} failed` : "healthy",
    },
  ];

  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="Audit events" value={String(auditEvents.length)} />
        <Metric label="Jobs" value={String(jobs.length)} />
        <Metric label="Kill switch" value={account?.killSwitch ?? "unknown"} />
      </div>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Audit Health Summary</h3>
            <p className="body-copy">
              Check whether audit coverage, evidence references, and background
              jobs are ready for incident review.
            </p>
          </div>
          <StatusChip
            label={
              blockedAuditEvents.length +
                failedAuditEvents.length +
                failedJobs.length >
              0
                ? "review needed"
                : "healthy"
            }
            tone={
              blockedAuditEvents.length +
                failedAuditEvents.length +
                failedJobs.length >
              0
                ? "warn"
                : "good"
            }
          />
        </div>
        <CompactReadinessGrid
          className="audit-health-grid"
          items={auditHealthItems}
        />
      </section>

      <section className="surface">
        <h3>Audit Timeline</h3>
        <div className="table audit-table">
          <div className="table-row table-head">
            <span>Time</span>
            <span>Outcome</span>
            <span>Actor</span>
            <span>Action</span>
            <span>Object</span>
            <span>Evidence</span>
          </div>
          {auditEvents.map((event) => (
            <div className="table-row" key={event.auditEventId}>
              <span>{event.occurredAt}</span>
              <span>
                <StatusChip
                  label={event.outcome}
                  tone={event.outcome === "succeeded" ? "good" : "danger"}
                />
              </span>
              <span>
                {event.actorType}: {event.actorId}
              </span>
              <span>{event.action}</span>
              <span>
                {event.objectType}: {event.objectId}
              </span>
              <span>{event.requestId ?? event.reasonCodes[0]}</span>
            </div>
          ))}
        </div>
        <div className="data-list wide">
          {auditEvents.map((event) => (
            <span key={`${event.auditEventId}-reason`}>
              {event.auditEventId}: {event.reasonCodes.join(", ")}
              {event.reason ? ` - ${event.reason}` : ""}
            </span>
          ))}
          <span>Raw Alpaca payloads omitted</span>
        </div>
      </section>
      <section className="surface">
        <h3>Jobs</h3>
        <div className="table compact">
          {jobs.map((job) => (
            <div className="table-row" key={job.id}>
              <span>{job.name}</span>
              <span>{job.status}</span>
              <span>{job.updatedAt}</span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

function StatusChip({
  label,
  tone = "neutral",
  withDot = true,
}: {
  label: string;
  tone?: "neutral" | "good" | "warn" | "danger";
  withDot?: boolean;
}) {
  return (
    <span className={`status-chip ${tone}`}>
      {withDot && <span aria-hidden="true" className="status-chip-dot" />}
      {label}
    </span>
  );
}

function formatPredictionMarketPrice(price: number | null) {
  if (price === null) {
    return "n/a";
  }
  return `${Math.round(price * 100)}c`;
}

function formatPredictionMarketProbability(probability: number | null) {
  if (probability === null) {
    return "No estimate";
  }
  return `${Math.round(probability * 100)}%`;
}

function getPredictionMarketStatusTone(
  status: PredictionMarketSearchResult["status"],
): "neutral" | "good" | "warn" {
  if (status === "open") {
    return "good";
  }
  if (status === "resolved") {
    return "warn";
  }
  return "neutral";
}

function getPredictionMarketResolutionTone(
  status: PredictionMarketSearchResult["resolutionStatus"],
): "neutral" | "good" | "warn" | "danger" {
  if (status === "resolved") {
    return "good";
  }
  if (status === "disputed" || status === "voided") {
    return "danger";
  }
  if (status === "pending") {
    return "warn";
  }
  return "neutral";
}

function getPredictionMarketDataStatusTone(
  status: PredictionMarketSearchResult["dataStatus"],
): "neutral" | "good" | "warn" | "danger" {
  if (status === "fresh") {
    return "good";
  }
  if (status === "missing") {
    return "danger";
  }
  if (status === "stale" || status === "incomplete") {
    return "warn";
  }
  return "neutral";
}

function getPredictionMarketCredentialTone(
  status: PredictionMarketCredentialReadinessResponse["credentialStatus"],
): "neutral" | "good" | "warn" | "danger" {
  if (status === "ready") {
    return "good";
  }
  if (status === "invalid" || status === "disabled") {
    return "danger";
  }
  if (status === "pending_validation") {
    return "warn";
  }
  return "neutral";
}

function getPredictionMarketGateTone(
  status:
    | PredictionMarketComplianceGateResponse["geoblockStatus"]
    | PredictionMarketComplianceGateResponse["complianceStatus"]
    | PredictionMarketComplianceGateResponse["checks"][number]["status"],
): "neutral" | "good" | "warn" | "danger" {
  if (status === "allowed" || status === "approved" || status === "passed") {
    return "good";
  }
  if (status === "blocked" || status === "failed") {
    return "danger";
  }
  if (
    status === "unknown" ||
    status === "not_checked" ||
    status === "not_reviewed" ||
    status === "not_implemented"
  ) {
    return "warn";
  }
  return "neutral";
}

function getPredictionMarketPositionTone(
  status: PredictionMarketPositionStatus,
): "neutral" | "good" | "warn" | "danger" {
  if (status === "redeemable" || status === "resolved") {
    return "good";
  }
  if (status === "open") {
    return "warn";
  }
  return "neutral";
}

function getPredictionMarketRealOrderTone(
  status: PredictionMarketRealOrderStatus,
): "neutral" | "good" | "warn" | "danger" {
  if (status === "filled" || status === "canceled") {
    return "good";
  }
  if (status === "rejected" || status === "failed") {
    return "danger";
  }
  if (
    status === "pending" ||
    status === "open" ||
    status === "partially_filled" ||
    status === "settlement_pending"
  ) {
    return "warn";
  }
  return "neutral";
}

function getPredictionMarketStrategySignalTone(
  status: "eligible" | "watch" | "blocked",
): "neutral" | "good" | "warn" | "danger" {
  if (status === "eligible") {
    return "good";
  }
  if (status === "blocked") {
    return "danger";
  }
  return "warn";
}

function getPredictionMarketOperationsTone(
  status: "ready" | "degraded" | "blocked" | "ok" | "warn",
): "neutral" | "good" | "warn" | "danger" {
  if (status === "ready" || status === "ok") {
    return "good";
  }
  if (status === "blocked") {
    return "danger";
  }
  if (status === "degraded" || status === "warn") {
    return "warn";
  }
  return "neutral";
}

function PredictionMarketsScreen({
  account,
  complianceGate,
  credentialReadiness,
  detailResponse,
  integrationSetups,
  onAddToWatchlist,
  onCreatePositionSyncGate,
  onCreateResolutionSyncGate,
  onCreateRealOrderCancelGate,
  onCreateRealOrderReconciliationGate,
  onCreateRealOrderPreviewGate,
  onCreateRealOrderSubmitGate,
  onCreateRiskEvaluation,
  onCreateMetadataSyncGate,
  onCreateOrderbookSyncGate,
  onCreateSimulatedOrderPreview,
  onLoadDetail,
  onLoadOrderbook,
  onRemoveFromWatchlist,
  onSaveWatchlistResearch,
  onSearch,
  operationsReadiness,
  orderbookResponse,
  positionsResponse,
  realOrdersResponse,
  redemptionGate,
  riskPolicy,
  searchResponse,
  simulationResponse,
  strategyIdeasResponse,
  watchlistResponse,
}: {
  account?: PlatformAccountView;
  complianceGate: PredictionMarketComplianceGateResponse | null;
  credentialReadiness: PredictionMarketCredentialReadinessResponse | null;
  detailResponse: PredictionMarketDetailResponse | null;
  integrationSetups: PredictionMarketIntegrationSetup[];
  onAddToWatchlist: (marketId: string) => Promise<void>;
  onCreatePositionSyncGate: () => Promise<PredictionMarketPositionSyncGateResponse | null>;
  onCreateResolutionSyncGate: () => Promise<PredictionMarketResolutionSyncGateResponse | null>;
  onCreateRealOrderCancelGate: (
    orderId: string,
  ) => Promise<PredictionMarketRealOrderCancelGateResponse | null>;
  onCreateRealOrderReconciliationGate: () => Promise<PredictionMarketRealOrderReconciliationGateResponse | null>;
  onCreateRealOrderPreviewGate: (
    body: CreatePredictionMarketRealOrderPreviewRequest,
  ) => Promise<PredictionMarketRealOrderPreviewGateResponse | null>;
  onCreateRealOrderSubmitGate: (
    body: CreatePredictionMarketRealOrderSubmitRequest,
  ) => Promise<PredictionMarketRealOrderSubmitGateResponse | null>;
  onCreateRiskEvaluation: (
    body: CreatePredictionMarketRiskEvaluationRequest,
  ) => Promise<PredictionMarketRiskEvaluationResponse | null>;
  onCreateMetadataSyncGate: (
    marketId: string,
  ) => Promise<PredictionMarketMetadataSyncGateResponse | null>;
  onCreateOrderbookSyncGate: (
    marketId: string,
  ) => Promise<PredictionMarketOrderbookSyncGateResponse | null>;
  onCreateSimulatedOrderPreview: (
    body: CreatePredictionMarketSimulatedOrderPreviewRequest,
  ) => Promise<void>;
  onLoadDetail: (marketId: string) => Promise<void>;
  onLoadOrderbook: (marketId: string) => Promise<void>;
  onRemoveFromWatchlist: (marketId: string) => Promise<void>;
  onSaveWatchlistResearch: (
    marketId: string,
    body: UpdatePredictionMarketWatchlistItemRequest,
  ) => Promise<void>;
  onSearch: (
    query: string,
    status: PredictionMarketStatus | null,
    filters?: Omit<PredictionMarketSearchParams, "query" | "status" | "limit">,
  ) => Promise<void>;
  operationsReadiness: PredictionMarketOperationsReadinessResponse | null;
  orderbookResponse: PredictionMarketOrderbookResponse | null;
  positionsResponse: PredictionMarketPositionsResponse | null;
  realOrdersResponse: PredictionMarketRealOrdersResponse | null;
  redemptionGate: PredictionMarketRedemptionGateResponse | null;
  riskPolicy: PredictionMarketRiskPolicyResponse | null;
  searchResponse: PredictionMarketSearchResponse | null;
  simulationResponse: PredictionMarketSimulatedOrderPreviewsResponse | null;
  strategyIdeasResponse: PredictionMarketStrategyIdeasResponse | null;
  watchlistResponse: PredictionMarketWatchlistResponse | null;
}) {
  const [query, setQuery] = useState(searchResponse?.query ?? "");
  const [statusFilter, setStatusFilter] = useState<
    PredictionMarketStatus | "all"
  >(searchResponse?.status ?? "all");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [tagFilter, setTagFilter] = useState("");
  const [minVolumeFilter, setMinVolumeFilter] = useState("");
  const [minLiquidityFilter, setMinLiquidityFilter] = useState("");
  const [closeAfterFilter, setCloseAfterFilter] = useState("");
  const [closeBeforeFilter, setCloseBeforeFilter] = useState("");
  const [researchMarketId, setResearchMarketId] = useState("");
  const [researchNote, setResearchNote] = useState("");
  const [researchTags, setResearchTags] = useState("");
  const [researchThesis, setResearchThesis] = useState("");
  const [researchProbability, setResearchProbability] = useState("");
  const [researchConfidence, setResearchConfidence] = useState<
    PredictionMarketResearchConfidence | ""
  >("");
  const [simulationMarketId, setSimulationMarketId] = useState("");
  const [simulationOutcomeTokenId, setSimulationOutcomeTokenId] = useState("");
  const [simulationSize, setSimulationSize] = useState("100");
  const [simulationLimitPrice, setSimulationLimitPrice] = useState("45");
  const [isSearching, setIsSearching] = useState(false);
  const [isCreatingSimulation, setIsCreatingSimulation] = useState(false);
  const [isCheckingRisk, setIsCheckingRisk] = useState(false);
  const [isCheckingRealPreviewGate, setIsCheckingRealPreviewGate] =
    useState(false);
  const [isCheckingRealSubmitGate, setIsCheckingRealSubmitGate] =
    useState(false);
  const [isCheckingRealCancelGate, setIsCheckingRealCancelGate] =
    useState(false);
  const [
    isCheckingRealReconciliationGate,
    setIsCheckingRealReconciliationGate,
  ] = useState(false);
  const [isCheckingMetadataSyncGate, setIsCheckingMetadataSyncGate] =
    useState(false);
  const [isCheckingOrderbookSyncGate, setIsCheckingOrderbookSyncGate] =
    useState(false);
  const [isCheckingPositionSyncGate, setIsCheckingPositionSyncGate] =
    useState(false);
  const [isCheckingResolutionSyncGate, setIsCheckingResolutionSyncGate] =
    useState(false);
  const [isSavingResearch, setIsSavingResearch] = useState(false);
  const [loadingMarketId, setLoadingMarketId] = useState("");
  const [loadingOrderbookMarketId, setLoadingOrderbookMarketId] = useState("");
  const [watchlistActionMarketId, setWatchlistActionMarketId] = useState("");
  const [searchError, setSearchError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [metadataSyncGateError, setMetadataSyncGateError] = useState("");
  const [metadataSyncGateResult, setMetadataSyncGateResult] =
    useState<PredictionMarketMetadataSyncGateResponse | null>(null);
  const [orderbookError, setOrderbookError] = useState("");
  const [orderbookSyncGateError, setOrderbookSyncGateError] = useState("");
  const [orderbookSyncGateResult, setOrderbookSyncGateResult] =
    useState<PredictionMarketOrderbookSyncGateResponse | null>(null);
  const [simulationError, setSimulationError] = useState("");
  const [riskEvaluationError, setRiskEvaluationError] = useState("");
  const [riskEvaluationResult, setRiskEvaluationResult] =
    useState<PredictionMarketRiskEvaluationResponse | null>(null);
  const [realPreviewGateError, setRealPreviewGateError] = useState("");
  const [realPreviewGateResult, setRealPreviewGateResult] =
    useState<PredictionMarketRealOrderPreviewGateResponse | null>(null);
  const [realSubmitGateError, setRealSubmitGateError] = useState("");
  const [realSubmitGateResult, setRealSubmitGateResult] =
    useState<PredictionMarketRealOrderSubmitGateResponse | null>(null);
  const [realCancelGateError, setRealCancelGateError] = useState("");
  const [realCancelGateResult, setRealCancelGateResult] =
    useState<PredictionMarketRealOrderCancelGateResponse | null>(null);
  const [realReconciliationGateError, setRealReconciliationGateError] =
    useState("");
  const [realReconciliationGateResult, setRealReconciliationGateResult] =
    useState<PredictionMarketRealOrderReconciliationGateResponse | null>(null);
  const [positionSyncGateError, setPositionSyncGateError] = useState("");
  const [positionSyncGateResult, setPositionSyncGateResult] =
    useState<PredictionMarketPositionSyncGateResponse | null>(null);
  const [resolutionSyncGateError, setResolutionSyncGateError] = useState("");
  const [resolutionSyncGateResult, setResolutionSyncGateResult] =
    useState<PredictionMarketResolutionSyncGateResponse | null>(null);
  const [watchlistError, setWatchlistError] = useState("");
  const polymarketSetup =
    integrationSetups.find((setup) => setup.provider === "polymarket") ??
    defaultPredictionMarketIntegrationSetups[0];
  const markets = searchResponse?.markets ?? [];
  const positions = positionsResponse?.positions ?? [];
  const realOrders = realOrdersResponse?.orders ?? [];
  const simulationPreviews = simulationResponse?.previews ?? [];
  const strategyIdeas = strategyIdeasResponse?.strategies ?? [];
  const operationsChecks = operationsReadiness?.checks ?? [];
  const watchlistItems = watchlistResponse?.items ?? [];
  const staleWatchlistItems = watchlistItems.filter(
    (item) => item.market.dataStatus !== "fresh",
  );
  const positionStatusOrder: PredictionMarketPositionStatus[] = [
    "open",
    "closed",
    "resolved",
    "redeemable",
  ];
  const positionGroups = positionStatusOrder.map((status) => ({
    status,
    count: positions.filter((position) => position.status === status).length,
  }));
  const watchlistedMarketIds = useMemo(
    () => new Set(watchlistItems.map((item) => item.marketId)),
    [watchlistItems],
  );
  const selectedResearchItem =
    watchlistItems.find((item) => item.marketId === researchMarketId) ??
    watchlistItems[0] ??
    null;
  const selectedMarket = detailResponse?.market ?? markets[0] ?? null;
  const relatedMarkets = detailResponse?.relatedMarkets ?? [];
  const simulationMarketValue =
    simulationMarketId ||
    selectedMarket?.marketId ||
    markets[0]?.marketId ||
    "";
  const selectedSimulationMarket =
    markets.find((market) => market.marketId === simulationMarketValue) ??
    selectedMarket;
  const simulationOutcomeValue =
    simulationOutcomeTokenId &&
    selectedSimulationMarket?.outcomes.some(
      (outcome) => outcome.outcomeTokenId === simulationOutcomeTokenId,
    )
      ? simulationOutcomeTokenId
      : (selectedSimulationMarket?.outcomes[0]?.outcomeTokenId ?? "");
  const selectedOrderbook =
    selectedMarket && orderbookResponse?.marketId === selectedMarket.marketId
      ? orderbookResponse
      : null;
  const selectedMetadataSyncGate =
    selectedMarket &&
    metadataSyncGateResult?.marketId === selectedMarket.marketId
      ? metadataSyncGateResult
      : null;
  const executionTone =
    polymarketSetup.executionStatus === "enabled"
      ? "good"
      : polymarketSetup.executionStatus === "read_only"
        ? "warn"
        : "danger";
  const realExecutionAvailable =
    polymarketSetup.executionStatus === "enabled" &&
    complianceGate?.geoblockStatus === "allowed";
  const realPreviewGateAvailable =
    realExecutionAvailable &&
    predictionMarketHasCapability(polymarketSetup, "order_preview");
  const realSubmitGateAvailable =
    realExecutionAvailable &&
    predictionMarketHasCapability(polymarketSetup, "order_submit");
  const uiActionAvailability = [
    {
      action: "Market search",
      status: predictionMarketHasCapability(polymarketSetup, "market_discovery")
        ? "available"
        : "hidden",
      reason: predictionMarketHasCapability(polymarketSetup, "market_discovery")
        ? "Read-only discovery capability is registered."
        : "Market discovery is not registered.",
    },
    {
      action: "Watchlist and research",
      status: predictionMarketHasCapability(polymarketSetup, "market_data")
        ? "available"
        : "hidden",
      reason: predictionMarketHasCapability(polymarketSetup, "market_data")
        ? "Market metadata is available without credentials."
        : "Market metadata capability is not registered.",
    },
    {
      action: "Simulated previews",
      status: predictionMarketHasCapability(polymarketSetup, "orderbook_read")
        ? "available"
        : "hidden",
      reason: predictionMarketHasCapability(polymarketSetup, "orderbook_read")
        ? "Simulation uses normalized orderbook data only."
        : "Orderbook read capability is not registered.",
    },
    {
      action: "Real order preview",
      status: realPreviewGateAvailable ? "available" : "hidden",
      reason: realPreviewGateAvailable
        ? "Execution and preview capability are enabled."
        : "Execution, geoblock, or preview capability is not enabled.",
    },
    {
      action: "Real order submit",
      status: realSubmitGateAvailable ? "available" : "hidden",
      reason: realSubmitGateAvailable
        ? "Execution and submit capability are enabled."
        : "Execution, geoblock, or submit capability is not enabled.",
    },
  ];

  useEffect(() => {
    if (!selectedResearchItem) {
      setResearchMarketId("");
      setResearchNote("");
      setResearchTags("");
      setResearchThesis("");
      setResearchProbability("");
      setResearchConfidence("");
      return;
    }
    setResearchMarketId(selectedResearchItem.marketId);
    setResearchNote(selectedResearchItem.note ?? "");
    setResearchTags(selectedResearchItem.tags.join(", "));
    setResearchThesis(selectedResearchItem.thesis ?? "");
    setResearchProbability(
      selectedResearchItem.probabilityEstimate === null
        ? ""
        : `${Math.round(selectedResearchItem.probabilityEstimate * 100)}`,
    );
    setResearchConfidence(selectedResearchItem.confidence ?? "");
    // Keyed on the market id: account reloads recreate watchlist items and
    // must not overwrite an in-progress draft.
  }, [selectedResearchItem?.marketId]);

  async function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const minVolume = minVolumeFilter.trim()
      ? Number(minVolumeFilter.trim())
      : undefined;
    const minLiquidity = minLiquidityFilter.trim()
      ? Number(minLiquidityFilter.trim())
      : undefined;
    if (
      (minVolume !== undefined &&
        (!Number.isFinite(minVolume) || minVolume < 0)) ||
      (minLiquidity !== undefined &&
        (!Number.isFinite(minLiquidity) || minLiquidity < 0))
    ) {
      setSearchError("Volume and liquidity filters must be positive numbers.");
      return;
    }
    setIsSearching(true);
    setSearchError("");
    try {
      await onSearch(query, statusFilter === "all" ? null : statusFilter, {
        category: categoryFilter.trim() || undefined,
        tag: tagFilter.trim() || undefined,
        minVolumeUsd: minVolume,
        minLiquidityUsd: minLiquidity,
        closeAfter: closeAfterFilter || undefined,
        closeBefore: closeBeforeFilter || undefined,
      });
    } catch (error) {
      setSearchError(
        error instanceof Error
          ? error.message
          : "Unable to search prediction markets.",
      );
    } finally {
      setIsSearching(false);
    }
  }

  async function loadDetail(marketId: string) {
    setLoadingMarketId(marketId);
    setDetailError("");
    try {
      await onLoadDetail(marketId);
    } catch (error) {
      setDetailError(
        error instanceof Error
          ? error.message
          : "Unable to load prediction market detail.",
      );
    } finally {
      setLoadingMarketId("");
    }
  }

  async function checkMetadataSyncGate() {
    if (!selectedMarket) return;

    setIsCheckingMetadataSyncGate(true);
    setMetadataSyncGateError("");
    try {
      const result = await onCreateMetadataSyncGate(selectedMarket.marketId);
      setMetadataSyncGateResult(result);
    } catch (error) {
      setMetadataSyncGateError(
        error instanceof Error
          ? error.message
          : "Unable to check prediction market metadata sync gate.",
      );
    } finally {
      setIsCheckingMetadataSyncGate(false);
    }
  }

  async function refreshOrderbook(marketId: string) {
    setLoadingOrderbookMarketId(marketId);
    setOrderbookError("");
    try {
      await onLoadOrderbook(marketId);
    } catch (error) {
      setOrderbookError(
        error instanceof Error
          ? error.message
          : "Unable to refresh prediction market orderbook.",
      );
    } finally {
      setLoadingOrderbookMarketId("");
    }
  }

  async function checkOrderbookSyncGate() {
    if (!selectedMarket) return;

    setIsCheckingOrderbookSyncGate(true);
    setOrderbookSyncGateError("");
    try {
      const result = await onCreateOrderbookSyncGate(selectedMarket.marketId);
      setOrderbookSyncGateResult(result);
    } catch (error) {
      setOrderbookSyncGateError(
        error instanceof Error
          ? error.message
          : "Unable to check prediction market orderbook sync gate.",
      );
    } finally {
      setIsCheckingOrderbookSyncGate(false);
    }
  }

  async function toggleWatchlist(marketId: string) {
    const isWatchlisted = watchlistedMarketIds.has(marketId);
    setWatchlistActionMarketId(marketId);
    setWatchlistError("");
    try {
      if (isWatchlisted) {
        await onRemoveFromWatchlist(marketId);
      } else {
        await onAddToWatchlist(marketId);
      }
    } catch (error) {
      setWatchlistError(
        error instanceof Error
          ? error.message
          : "Unable to update prediction market watchlist.",
      );
    } finally {
      setWatchlistActionMarketId("");
    }
  }

  async function submitResearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedResearchItem) return;

    const probabilityText = researchProbability.trim();
    const probability = probabilityText ? Number(probabilityText) : null;
    if (
      probability !== null &&
      (!Number.isFinite(probability) || probability < 0 || probability > 100)
    ) {
      setWatchlistError("Probability estimate must be between 0 and 100.");
      return;
    }

    setIsSavingResearch(true);
    setWatchlistError("");
    try {
      await onSaveWatchlistResearch(selectedResearchItem.marketId, {
        note: researchNote.trim() || null,
        tags: researchTags
          .split(",")
          .map((tag) => tag.trim())
          .filter(Boolean)
          .slice(0, 8),
        thesis: researchThesis.trim() || null,
        probabilityEstimate:
          probability === null ? null : Number((probability / 100).toFixed(4)),
        confidence: researchConfidence || null,
      });
    } catch (error) {
      setWatchlistError(
        error instanceof Error
          ? error.message
          : "Unable to save prediction market research notes.",
      );
    } finally {
      setIsSavingResearch(false);
    }
  }

  function resetSimulationGateState() {
    setRiskEvaluationResult(null);
    setRiskEvaluationError("");
    setRealPreviewGateResult(null);
    setRealPreviewGateError("");
    setRealSubmitGateResult(null);
    setRealSubmitGateError("");
  }

  function updateSimulationMarket(marketId: string) {
    setSimulationMarketId(marketId);
    const nextMarket =
      markets.find((market) => market.marketId === marketId) ??
      (selectedMarket?.marketId === marketId ? selectedMarket : null);
    setSimulationOutcomeTokenId(nextMarket?.outcomes[0]?.outcomeTokenId ?? "");
    resetSimulationGateState();
  }

  async function createStrategySimulationPreview(
    draft: CreatePredictionMarketSimulatedOrderPreviewRequest,
  ) {
    setSimulationMarketId(draft.marketId);
    setSimulationOutcomeTokenId(draft.outcomeTokenId);
    setSimulationSize(`${draft.size}`);
    setSimulationLimitPrice(`${Number((draft.limitPrice * 100).toFixed(2))}`);
    resetSimulationGateState();
    setIsCreatingSimulation(true);
    setSimulationError("");
    try {
      await onCreateSimulatedOrderPreview({
        marketId: draft.marketId,
        outcomeTokenId: draft.outcomeTokenId,
        side: draft.side,
        orderType: draft.orderType,
        size: draft.size,
        limitPrice: draft.limitPrice,
      });
    } catch (error) {
      setSimulationError(
        error instanceof Error
          ? error.message
          : "Unable to create simulated prediction market preview.",
      );
    } finally {
      setIsCreatingSimulation(false);
    }
  }

  async function submitSimulation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedSimulationMarket || !simulationOutcomeValue) return;

    const size = Number(simulationSize);
    const limitPricePercent = Number(simulationLimitPrice);
    if (!Number.isFinite(size) || size <= 0) {
      setSimulationError("Size must be greater than zero.");
      return;
    }
    if (
      !Number.isFinite(limitPricePercent) ||
      limitPricePercent < 0 ||
      limitPricePercent > 100
    ) {
      setSimulationError("Limit price must be between 0 and 100.");
      return;
    }

    setIsCreatingSimulation(true);
    setSimulationError("");
    try {
      await onCreateSimulatedOrderPreview({
        marketId: selectedSimulationMarket.marketId,
        outcomeTokenId: simulationOutcomeValue,
        side: "buy",
        orderType: "limit",
        size,
        limitPrice: Number((limitPricePercent / 100).toFixed(4)),
      });
    } catch (error) {
      setSimulationError(
        error instanceof Error
          ? error.message
          : "Unable to create simulated prediction market preview.",
      );
    } finally {
      setIsCreatingSimulation(false);
    }
  }

  async function checkRiskEvaluation() {
    if (!selectedSimulationMarket || !simulationOutcomeValue) return;

    const size = Number(simulationSize);
    const limitPricePercent = Number(simulationLimitPrice);
    if (!Number.isFinite(size) || size <= 0) {
      setRiskEvaluationError("Size must be greater than zero.");
      return;
    }
    if (
      !Number.isFinite(limitPricePercent) ||
      limitPricePercent < 0 ||
      limitPricePercent > 100
    ) {
      setRiskEvaluationError("Limit price must be between 0 and 100.");
      return;
    }

    setIsCheckingRisk(true);
    setRiskEvaluationError("");
    try {
      const result = await onCreateRiskEvaluation({
        marketId: selectedSimulationMarket.marketId,
        outcomeTokenId: simulationOutcomeValue,
        side: "buy",
        orderType: "limit",
        size,
        limitPrice: Number((limitPricePercent / 100).toFixed(4)),
      });
      setRiskEvaluationResult(result);
    } catch (error) {
      setRiskEvaluationError(
        error instanceof Error
          ? error.message
          : "Unable to check prediction market risk.",
      );
    } finally {
      setIsCheckingRisk(false);
    }
  }

  async function checkRealPreviewGate() {
    if (!selectedSimulationMarket || !simulationOutcomeValue) return;

    const size = Number(simulationSize);
    const limitPricePercent = Number(simulationLimitPrice);
    if (!Number.isFinite(size) || size <= 0) {
      setRealPreviewGateError("Size must be greater than zero.");
      return;
    }
    if (
      !Number.isFinite(limitPricePercent) ||
      limitPricePercent < 0 ||
      limitPricePercent > 100
    ) {
      setRealPreviewGateError("Limit price must be between 0 and 100.");
      return;
    }

    setIsCheckingRealPreviewGate(true);
    setRealPreviewGateError("");
    try {
      const result = await onCreateRealOrderPreviewGate({
        marketId: selectedSimulationMarket.marketId,
        outcomeTokenId: simulationOutcomeValue,
        side: "buy",
        orderType: "limit",
        size,
        limitPrice: Number((limitPricePercent / 100).toFixed(4)),
      });
      setRealPreviewGateResult(result);
      setRealSubmitGateResult(null);
      setRealSubmitGateError("");
    } catch (error) {
      setRealPreviewGateError(
        error instanceof Error
          ? error.message
          : "Unable to check real prediction market preview gate.",
      );
    } finally {
      setIsCheckingRealPreviewGate(false);
    }
  }

  async function checkRealSubmitGate() {
    if (!realPreviewGateResult) return;

    setIsCheckingRealSubmitGate(true);
    setRealSubmitGateError("");
    try {
      const result = await onCreateRealOrderSubmitGate({
        previewId: realPreviewGateResult.id,
        idempotencyKey: `submit-${realPreviewGateResult.id}`,
      });
      setRealSubmitGateResult(result);
    } catch (error) {
      setRealSubmitGateError(
        error instanceof Error
          ? error.message
          : "Unable to check real prediction market submit gate.",
      );
    } finally {
      setIsCheckingRealSubmitGate(false);
    }
  }

  async function checkRealCancelGate() {
    const orderId = realOrders[0]?.id ?? "real-order-not-created";

    setIsCheckingRealCancelGate(true);
    setRealCancelGateError("");
    try {
      const result = await onCreateRealOrderCancelGate(orderId);
      setRealCancelGateResult(result);
    } catch (error) {
      setRealCancelGateError(
        error instanceof Error
          ? error.message
          : "Unable to check real prediction market cancel gate.",
      );
    } finally {
      setIsCheckingRealCancelGate(false);
    }
  }

  async function checkRealReconciliationGate() {
    setIsCheckingRealReconciliationGate(true);
    setRealReconciliationGateError("");
    try {
      const result = await onCreateRealOrderReconciliationGate();
      setRealReconciliationGateResult(result);
    } catch (error) {
      setRealReconciliationGateError(
        error instanceof Error
          ? error.message
          : "Unable to check real prediction market reconciliation gate.",
      );
    } finally {
      setIsCheckingRealReconciliationGate(false);
    }
  }

  async function checkPositionSyncGate() {
    setIsCheckingPositionSyncGate(true);
    setPositionSyncGateError("");
    try {
      const result = await onCreatePositionSyncGate();
      setPositionSyncGateResult(result);
    } catch (error) {
      setPositionSyncGateError(
        error instanceof Error
          ? error.message
          : "Unable to check Polymarket position sync gate.",
      );
    } finally {
      setIsCheckingPositionSyncGate(false);
    }
  }

  async function checkResolutionSyncGate() {
    setIsCheckingResolutionSyncGate(true);
    setResolutionSyncGateError("");
    try {
      const result = await onCreateResolutionSyncGate();
      setResolutionSyncGateResult(result);
    } catch (error) {
      setResolutionSyncGateError(
        error instanceof Error
          ? error.message
          : "Unable to check Polymarket resolution sync gate.",
      );
    } finally {
      setIsCheckingResolutionSyncGate(false);
    }
  }

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Prediction Markets</h3>
            <p className="body-copy">
              Polymarket is available as a separate venue for read-only market
              intelligence. Execution stays disabled until custody, compliance,
              geoblock, audit, and kill-switch gates are implemented.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={formatCredentialStatus(polymarketSetup.executionStatus)}
              tone={executionTone}
            />
            <StatusChip label={polymarketSetup.label} tone="neutral" />
            {account && <StatusChip label={account.name} tone="neutral" />}
          </div>
        </div>
        <div className="metric-grid">
          <Metric
            label="Venue type"
            value={polymarketSetup.venueType.replace(/_/g, " ")}
          />
          <Metric
            label="Environments"
            value={polymarketSetup.supportedEnvironments.join(" / ")}
          />
          <Metric
            label="Collateral"
            value={polymarketSetup.supportedCollateralCurrencies.join(" / ")}
          />
          <Metric
            label="Capabilities"
            value={`${polymarketSetup.capabilities.length}`}
          />
        </div>
        <div className="table compact">
          <div className="table-row table-head">
            <span>UI action</span>
            <span>Visibility</span>
            <span>Source</span>
          </div>
          {uiActionAvailability.map((item) => (
            <div className="table-row" key={item.action}>
              <span>{item.action}</span>
              <span>
                <StatusChip
                  label={item.status}
                  tone={item.status === "available" ? "good" : "warn"}
                />
              </span>
              <span>{item.reason}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Credential Readiness</h3>
            <p className="body-copy">
              Polymarket credential setup is metadata-only in this slice. Secret
              storage and validation must stay backend-owned before execution
              can be enabled.
            </p>
          </div>
          <div className="status-stack">
            {credentialReadiness && (
              <>
                <StatusChip
                  label={formatCredentialStatus(
                    credentialReadiness.credentialStatus,
                  )}
                  tone={getPredictionMarketCredentialTone(
                    credentialReadiness.credentialStatus,
                  )}
                />
                <StatusChip
                  label={
                    credentialReadiness.executionEnabled
                      ? "Execution enabled"
                      : "Execution blocked"
                  }
                  tone={
                    credentialReadiness.executionEnabled ? "good" : "danger"
                  }
                />
              </>
            )}
          </div>
        </div>
        {!credentialReadiness ? (
          <EmptyState label="Credential readiness metadata is not available for this account." />
        ) : (
          <div className="stack">
            <div className="metric-grid">
              <Metric
                label="Environment"
                value={credentialReadiness.environment}
              />
              <Metric
                label="Validation"
                value={formatCredentialStatus(
                  credentialReadiness.validationStatus,
                )}
              />
              <Metric
                label="Wallet"
                value={credentialReadiness.walletAddress ?? "Not stored"}
              />
              <Metric
                label="Funder"
                value={credentialReadiness.funderAddress ?? "Not stored"}
              />
            </div>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Requirement</span>
                <span>Storage</span>
                <span>Status</span>
              </div>
              {credentialReadiness.requiredSecrets.map((secret) => (
                <div className="table-row" key={secret.id}>
                  <span>{secret.label}</span>
                  <span>{secret.storage.replace(/_/g, " ")}</span>
                  <span>
                    <StatusChip
                      label={secret.status}
                      tone={secret.status === "stored" ? "good" : "warn"}
                    />
                  </span>
                </div>
              ))}
            </div>
            <div className="data-list wide">
              {credentialReadiness.blockedReasons.map((reason) => (
                <span key={reason}>{reason}</span>
              ))}
            </div>
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Compliance Gate</h3>
            <p className="body-copy">
              Real Polymarket order placement remains blocked until geoblock,
              compliance, account execution, and real-preview checks pass
              server-side near order time.
            </p>
          </div>
          <div className="status-stack">
            {complianceGate && (
              <>
                <StatusChip
                  label={`Geoblock ${formatCredentialStatus(
                    complianceGate.geoblockStatus,
                  )}`}
                  tone={getPredictionMarketGateTone(
                    complianceGate.geoblockStatus,
                  )}
                />
                <StatusChip
                  label={
                    complianceGate.executionEnabled
                      ? "Execution enabled"
                      : "Execution blocked"
                  }
                  tone={complianceGate.executionEnabled ? "good" : "danger"}
                />
              </>
            )}
          </div>
        </div>
        {!complianceGate ? (
          <EmptyState label="Compliance gate metadata is not available for this account." />
        ) : (
          <div className="stack">
            <div className="metric-grid">
              <Metric label="Environment" value={complianceGate.environment} />
              <Metric
                label="Compliance"
                value={formatCredentialStatus(complianceGate.complianceStatus)}
              />
              <Metric
                label="Last check"
                value={complianceGate.checkedAt ?? "Not checked"}
              />
              <Metric
                label="Refresh"
                value={
                  complianceGate.requiresRefreshBeforeOrder
                    ? "Required before order"
                    : "Not required"
                }
              />
            </div>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Gate</span>
                <span>Status</span>
                <span>Required</span>
              </div>
              {complianceGate.checks.map((check) => (
                <div className="table-row" key={check.id}>
                  <span>{check.label}</span>
                  <span>
                    <StatusChip
                      label={formatCredentialStatus(check.status)}
                      tone={getPredictionMarketGateTone(check.status)}
                    />
                  </span>
                  <span>{check.requiredBeforeExecution ? "Yes" : "No"}</span>
                </div>
              ))}
            </div>
            <div className="data-list wide">
              {complianceGate.blockedReasons.map((reason) => (
                <span key={reason}>{reason}</span>
              ))}
            </div>
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Operations Readiness</h3>
            <p className="body-copy">
              Runtime readiness exposes Polymarket environment names only;
              provider connectivity and execution remain gated server-side.
            </p>
          </div>
          <div className="status-stack">
            {operationsReadiness && (
              <>
                <StatusChip
                  label={formatCredentialStatus(operationsReadiness.status)}
                  tone={getPredictionMarketOperationsTone(
                    operationsReadiness.status,
                  )}
                />
                <StatusChip
                  label={
                    operationsReadiness.rawPayloadStored
                      ? "Raw payload stored"
                      : "Metadata only"
                  }
                  tone={operationsReadiness.rawPayloadStored ? "warn" : "good"}
                />
              </>
            )}
          </div>
        </div>
        {!operationsReadiness ? (
          <EmptyState label="Polymarket operations readiness is not available for this account." />
        ) : (
          <div className="stack">
            <div className="metric-grid">
              <Metric label="Source" value={operationsReadiness.source} />
              <Metric
                label="Provider request"
                value={
                  operationsReadiness.providerRequestAttempted
                    ? "Attempted"
                    : "Not attempted"
                }
              />
              <Metric
                label="Configured env"
                value={`${operationsChecks.reduce(
                  (total, check) => total + check.configuredEnv.length,
                  0,
                )}`}
              />
              <Metric
                label="Missing env"
                value={`${operationsChecks.reduce(
                  (total, check) => total + check.missingEnv.length,
                  0,
                )}`}
              />
            </div>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Check</span>
                <span>Status</span>
                <span>Required for</span>
                <span>Configured</span>
                <span>Missing</span>
              </div>
              {operationsChecks.map((check) => (
                <div className="table-row" key={check.id}>
                  <span>
                    <strong>{check.label}</strong>
                    <span>{check.message}</span>
                  </span>
                  <span>
                    <StatusChip
                      label={check.status}
                      tone={getPredictionMarketOperationsTone(check.status)}
                    />
                  </span>
                  <span>{formatCredentialStatus(check.requiredFor)}</span>
                  <span>{check.configuredEnv.join(", ") || "None"}</span>
                  <span>{check.missingEnv.join(", ") || "None"}</span>
                </div>
              ))}
            </div>
            <div className="data-list wide">
              {operationsChecks.flatMap((check) =>
                check.reasonCodes.map((code) => (
                  <span key={`${check.id}-${code}`}>{code}</span>
                )),
              )}
            </div>
            <div className="data-list wide">
              {operationsReadiness.warnings.map((warning) => (
                <span key={warning}>{warning}</span>
              ))}
            </div>
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Redemption Gate</h3>
            <p className="body-copy">
              Redemption is treated as a separate wallet action. The UI stays
              read-only until credentials, geoblock, compliance, and adapter
              readiness pass server-side.
            </p>
          </div>
          <div className="status-stack">
            {redemptionGate && (
              <>
                <StatusChip
                  label={formatCredentialStatus(
                    redemptionGate.redemptionStatus,
                  )}
                  tone="danger"
                />
                <StatusChip label="Redeem blocked" tone="danger" />
              </>
            )}
          </div>
        </div>
        {!redemptionGate ? (
          <EmptyState label="Redemption gate metadata is not available for this account." />
        ) : (
          <div className="stack">
            <div className="metric-grid">
              <Metric label="Environment" value={redemptionGate.environment} />
              <Metric
                label="Last check"
                value={redemptionGate.checkedAt ?? "Not checked"}
              />
              <Metric
                label="Refresh"
                value={
                  redemptionGate.requiresRefreshBeforeRedeem
                    ? "Required before redeem"
                    : "Not required"
                }
              />
              <Metric
                label="Provider request"
                value={
                  redemptionGate.providerRequestAttempted
                    ? "Attempted"
                    : "Not attempted"
                }
              />
            </div>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Gate</span>
                <span>Status</span>
                <span>Required</span>
              </div>
              {redemptionGate.checks.map((check) => (
                <div className="table-row" key={check.id}>
                  <span>{check.label}</span>
                  <span>
                    <StatusChip
                      label={formatCredentialStatus(check.status)}
                      tone={getPredictionMarketGateTone(check.status)}
                    />
                  </span>
                  <span>{check.requiredBeforeRedemption ? "Yes" : "No"}</span>
                </div>
              ))}
            </div>
            <div className="data-list wide">
              {redemptionGate.blockedReasonCodes.map((code) => (
                <span key={code}>{code}</span>
              ))}
            </div>
            <div className="data-list wide">
              {redemptionGate.blockedReasons.map((reason) => (
                <span key={reason}>{reason}</span>
              ))}
            </div>
          </div>
        )}
        <div className="action-row">
          <button
            disabled={isCheckingResolutionSyncGate}
            onClick={checkResolutionSyncGate}
            type="button"
          >
            {isCheckingResolutionSyncGate
              ? "Checking resolution..."
              : "Check resolution sync"}
          </button>
        </div>
        {resolutionSyncGateError && (
          <div className="form-status tone-danger">
            Resolution sync gate failed: {resolutionSyncGateError}
          </div>
        )}
        {resolutionSyncGateResult && (
          <div className="stack">
            <div className="table compact">
              <div className="table-row table-head">
                <span>Resolution sync gate</span>
                <span>Status</span>
                <span>Provider call</span>
                <span>Worker job</span>
                <span>Accepted</span>
              </div>
              <div className="table-row">
                <span>
                  <strong>{resolutionSyncGateResult.id}</strong>
                  <span>{resolutionSyncGateResult.source}</span>
                </span>
                <span>
                  <StatusChip
                    label={resolutionSyncGateResult.syncStatus}
                    tone="danger"
                  />
                </span>
                <span>
                  {resolutionSyncGateResult.providerRequestAttempted
                    ? "Attempted"
                    : "Not attempted"}
                </span>
                <span>
                  {resolutionSyncGateResult.workerJobQueued
                    ? "Queued"
                    : "Not queued"}
                </span>
                <span>
                  {resolutionSyncGateResult.syncAccepted
                    ? "Accepted"
                    : "Blocked"}
                </span>
              </div>
            </div>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Gate</span>
                <span>Status</span>
                <span>Required</span>
              </div>
              {resolutionSyncGateResult.checks.map((check) => (
                <div className="table-row" key={check.id}>
                  <span>{check.label}</span>
                  <span>
                    <StatusChip
                      label={formatCredentialStatus(check.status)}
                      tone={getPredictionMarketGateTone(check.status)}
                    />
                  </span>
                  <span>
                    {check.requiredBeforeResolutionSync ? "Yes" : "No"}
                  </span>
                </div>
              ))}
            </div>
            <div className="data-list wide">
              {resolutionSyncGateResult.blockedReasonCodes.map((code) => (
                <span key={code}>{code}</span>
              ))}
            </div>
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Risk Controls</h3>
            <p className="body-copy">
              Polymarket risk limits are tracked separately from stock and cash
              guardrails. Draft evaluation is available, while enforcement on
              preview and submit remains server-side follow-up work.
            </p>
          </div>
          <div className="status-stack">
            {riskPolicy && (
              <>
                <StatusChip
                  label={formatCredentialStatus(riskPolicy.policyStatus)}
                  tone="warn"
                />
                <StatusChip
                  label={
                    riskPolicy.riskEvaluationEnabled
                      ? "Evaluation enabled"
                      : "Evaluation disabled"
                  }
                  tone={riskPolicy.riskEvaluationEnabled ? "good" : "warn"}
                />
              </>
            )}
          </div>
        </div>
        {!riskPolicy ? (
          <EmptyState label="Prediction-market risk policy metadata is not available for this account." />
        ) : (
          <div className="stack">
            <div className="metric-grid">
              <Metric
                label="Max order"
                value={formatCurrency(riskPolicy.maxOrderNotionalUsd)}
              />
              <Metric
                label="Market exposure"
                value={formatCurrency(riskPolicy.maxMarketExposureUsd)}
              />
              <Metric
                label="Event exposure"
                value={formatCurrency(riskPolicy.maxEventExposureUsd)}
              />
              <Metric
                label="Category exposure"
                value={formatCurrency(riskPolicy.maxCategoryExposureUsd)}
              />
              <Metric
                label="Min liquidity"
                value={formatCurrency(riskPolicy.minLiquidityUsd)}
              />
            </div>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Control</span>
                <span>Value</span>
                <span>Status</span>
              </div>
              <div className="table-row">
                <span>Allowed categories</span>
                <span>{riskPolicy.allowedCategories.join(", ")}</span>
                <span>
                  <StatusChip label="static" tone="neutral" />
                </span>
              </div>
              <div className="table-row">
                <span>Blocked categories</span>
                <span>{riskPolicy.blockedCategories.join(", ")}</span>
                <span>
                  <StatusChip label="static" tone="warn" />
                </span>
              </div>
              <div className="table-row">
                <span>Preview risk check</span>
                <span>
                  {riskPolicy.requiresRiskCheckBeforePreview
                    ? "Required"
                    : "Not required"}
                </span>
                <span>
                  <StatusChip
                    label={
                      riskPolicy.riskEvaluationEnabled
                        ? "standalone"
                        : "not wired"
                    }
                    tone={riskPolicy.riskEvaluationEnabled ? "good" : "warn"}
                  />
                </span>
              </div>
              <div className="table-row">
                <span>Submit risk check</span>
                <span>
                  {riskPolicy.requiresRiskCheckBeforeSubmit
                    ? "Required"
                    : "Not required"}
                </span>
                <span>
                  <StatusChip
                    label={
                      riskPolicy.riskEvaluationEnabled
                        ? "standalone"
                        : "not wired"
                    }
                    tone={riskPolicy.riskEvaluationEnabled ? "good" : "warn"}
                  />
                </span>
              </div>
            </div>
            <div className="data-list wide">
              {riskPolicy.warnings.map((warning) => (
                <span key={warning}>{warning}</span>
              ))}
            </div>
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Strategy Ideas</h3>
            <p className="body-copy">
              Prediction-market strategy artifacts stay separate from equity
              strategies and only identify simulation-ready candidates.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={strategyIdeasResponse?.source ?? "static_strategy_sample"}
              tone="neutral"
            />
            <StatusChip
              label={`${strategyIdeas.length} ideas`}
              tone="neutral"
            />
          </div>
        </div>
        {!strategyIdeasResponse ? (
          <EmptyState label="Prediction-market strategy ideas are not available for this account." />
        ) : strategyIdeas.length === 0 ? (
          <EmptyState label="No prediction-market strategy ideas are available." />
        ) : (
          <div className="stack">
            {strategyIdeas.map((strategy) => (
              <div className="table compact" key={strategy.id}>
                <div className="table-row table-head">
                  <span>{strategy.name}</span>
                  <span>Filters</span>
                  <span>Venue</span>
                  <span>Simulation</span>
                  <span>Execution</span>
                </div>
                <div className="table-row">
                  <span>
                    <strong>{strategy.status}</strong>
                    <span>{strategy.description}</span>
                  </span>
                  <span>
                    {strategy.categories.join(", ")}
                    <span>
                      {formatCurrency(strategy.minLiquidityUsd)} min liquidity
                    </span>
                  </span>
                  <span>{strategy.venue}</span>
                  <span>
                    {strategy.simulatedPreviewEnabled ? "Enabled" : "Disabled"}
                  </span>
                  <span>
                    {strategy.realExecutionEnabled ? "Enabled" : "Blocked"}
                  </span>
                </div>
                <div className="table-row">
                  <span>
                    <strong>Backtest summary</strong>
                    <span>
                      {strategy.backtestWindowDays} days /{" "}
                      {strategy.backtestSampleCount} samples
                    </span>
                  </span>
                  <span>
                    Win rate {formatPercent(strategy.backtestWinRate * 100)}
                  </span>
                  <span>
                    Avg return{" "}
                    {formatCurrency(strategy.backtestAverageReturnUsd)}
                  </span>
                  <span>
                    Drawdown {formatCurrency(strategy.backtestMaxDrawdownUsd)}
                  </span>
                  <span>
                    <StatusChip
                      label={
                        strategy.backtestAvailable
                          ? "static sample"
                          : "unavailable"
                      }
                      tone={strategy.backtestAvailable ? "warn" : "neutral"}
                    />
                  </span>
                </div>
                <div className="table-row table-head">
                  <span>Candidate</span>
                  <span>Probability</span>
                  <span>Liquidity</span>
                  <span>Status</span>
                  <span>Reasons</span>
                </div>
                {strategy.candidates.map((candidate) => (
                  <div
                    className="table-row"
                    key={`${strategy.id}-${candidate.marketId}`}
                  >
                    <span>
                      <strong>{candidate.outcomeLabel}</strong>
                      <span>{candidate.marketQuestion}</span>
                    </span>
                    <span>
                      {formatPredictionMarketProbability(
                        candidate.currentProbability,
                      )}
                      <span>
                        Target{" "}
                        {formatPredictionMarketProbability(
                          candidate.targetProbabilityMin,
                        )}{" "}
                        to{" "}
                        {formatPredictionMarketProbability(
                          candidate.targetProbabilityMax,
                        )}
                      </span>
                    </span>
                    <span>
                      {formatCurrency(candidate.liquidityUsd)}
                      <span>{formatCurrency(candidate.volumeUsd)} volume</span>
                    </span>
                    <span className="status-stack">
                      <StatusChip
                        label={candidate.signalStatus}
                        tone={getPredictionMarketStrategySignalTone(
                          candidate.signalStatus,
                        )}
                      />
                      {candidate.simulatedPreviewEligible && (
                        <StatusChip label="sim ready" tone="good" />
                      )}
                    </span>
                    <span>
                      {candidate.reasonCodes.length > 0
                        ? candidate.reasonCodes.join(", ")
                        : "None"}
                      {candidate.simulatedPreviewDraft && (
                        <button
                          disabled={isCreatingSimulation}
                          onClick={() => {
                            if (candidate.simulatedPreviewDraft) {
                              void createStrategySimulationPreview(
                                candidate.simulatedPreviewDraft,
                              );
                            }
                          }}
                          type="button"
                        >
                          {isCreatingSimulation
                            ? "Simulating..."
                            : "Create sim preview"}
                        </button>
                      )}
                    </span>
                  </div>
                ))}
                <div className="data-list wide">
                  {strategy.reasonCodes.map((code) => (
                    <span key={code}>{code}</span>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Simulated Trading</h3>
            <p className="body-copy">
              Create simulation-only limit previews from the static orderbook.
              These records are not real Polymarket orders.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip label="Simulation only" tone="good" />
            <StatusChip
              label={`${simulationPreviews.length} saved`}
              tone="neutral"
            />
          </div>
        </div>
        <form className="credential-form" onSubmit={submitSimulation}>
          <label>
            Market
            <select
              disabled={markets.length === 0}
              onChange={(event) => updateSimulationMarket(event.target.value)}
              value={simulationMarketValue}
            >
              {markets.map((market) => (
                <option key={market.marketId} value={market.marketId}>
                  {market.marketQuestion}
                </option>
              ))}
            </select>
          </label>
          <label>
            Outcome
            <select
              disabled={!selectedSimulationMarket}
              onChange={(event) =>
                setSimulationOutcomeTokenId(event.target.value)
              }
              value={simulationOutcomeValue}
            >
              {(selectedSimulationMarket?.outcomes ?? []).map((outcome) => (
                <option
                  key={outcome.outcomeTokenId}
                  value={outcome.outcomeTokenId}
                >
                  {outcome.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Side
            <select disabled value="buy">
              <option value="buy">Buy</option>
            </select>
          </label>
          <label>
            Order type
            <select disabled value="limit">
              <option value="limit">Limit</option>
            </select>
          </label>
          <label>
            Size
            <input
              min="1"
              onChange={(event) => setSimulationSize(event.target.value)}
              step="1"
              type="number"
              value={simulationSize}
            />
          </label>
          <label>
            Limit price (%)
            <input
              max="100"
              min="0"
              onChange={(event) => setSimulationLimitPrice(event.target.value)}
              step="1"
              type="number"
              value={simulationLimitPrice}
            />
          </label>
          <div className="action-row">
            <button
              disabled={
                isCheckingRisk ||
                !selectedSimulationMarket ||
                !simulationOutcomeValue
              }
              onClick={checkRiskEvaluation}
              type="button"
            >
              {isCheckingRisk ? "Checking risk..." : "Check risk"}
            </button>
            <button
              disabled={
                isCreatingSimulation ||
                !selectedSimulationMarket ||
                !simulationOutcomeValue
              }
              type="submit"
            >
              {isCreatingSimulation ? "Simulating..." : "Create preview"}
            </button>
            {realPreviewGateAvailable && (
              <button
                disabled={
                  isCheckingRealPreviewGate ||
                  !selectedSimulationMarket ||
                  !simulationOutcomeValue
                }
                onClick={checkRealPreviewGate}
                type="button"
              >
                {isCheckingRealPreviewGate ? "Checking..." : "Check real gate"}
              </button>
            )}
          </div>
        </form>
        {simulationError && (
          <div className="form-status tone-danger">
            Simulation failed: {simulationError}
          </div>
        )}
        {riskEvaluationError && (
          <div className="form-status tone-danger">
            Risk check failed: {riskEvaluationError}
          </div>
        )}
        {riskEvaluationResult && (
          <div className="stack">
            <div className="table compact">
              <div className="table-row table-head">
                <span>Risk check</span>
                <span>Status</span>
                <span>Notional</span>
                <span>Enforced</span>
                <span>Source</span>
              </div>
              <div className="table-row">
                <span>
                  <strong>{riskEvaluationResult.outcomeLabel}</strong>
                  <span>{riskEvaluationResult.marketQuestion}</span>
                </span>
                <span>
                  <StatusChip
                    label={riskEvaluationResult.status}
                    tone={
                      riskEvaluationResult.status === "passed"
                        ? "good"
                        : "danger"
                    }
                  />
                </span>
                <span>
                  {formatCurrency(riskEvaluationResult.requestedNotionalUsd)}
                </span>
                <span>
                  {riskEvaluationResult.enforcementEnabled ? "Yes" : "No"}
                </span>
                <span>{riskEvaluationResult.source}</span>
              </div>
            </div>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Guardrail</span>
                <span>Status</span>
                <span>Observed</span>
                <span>Limit</span>
                <span>Reasons</span>
              </div>
              {riskEvaluationResult.checks.map((check) => (
                <div className="table-row" key={check.id}>
                  <span>{check.label}</span>
                  <span>
                    <StatusChip
                      label={check.status}
                      tone={check.status === "passed" ? "good" : "danger"}
                    />
                  </span>
                  <span>{formatNullableCurrency(check.observedValueUsd)}</span>
                  <span>{formatNullableCurrency(check.limitValueUsd)}</span>
                  <span>
                    {check.reasonCodes.length > 0
                      ? check.reasonCodes.join(", ")
                      : "None"}
                  </span>
                </div>
              ))}
            </div>
            <div className="data-list wide">
              {riskEvaluationResult.warnings.map((warning) => (
                <span key={warning}>{warning}</span>
              ))}
            </div>
          </div>
        )}
        {realPreviewGateError && (
          <div className="form-status tone-danger">
            Real preview gate failed: {realPreviewGateError}
          </div>
        )}
        {realPreviewGateResult && (
          <div className="table compact">
            <div className="table-row table-head">
              <span>Real preview gate</span>
              <span>Status</span>
              <span>Requested cost</span>
              <span>Provider call</span>
              <span>Submit</span>
            </div>
            <div className="table-row">
              <span>
                <strong>{realPreviewGateResult.outcomeLabel}</strong>
                <span>{realPreviewGateResult.marketQuestion}</span>
              </span>
              <span>
                <StatusChip
                  label={realPreviewGateResult.status}
                  tone="danger"
                />
              </span>
              <span>
                {formatCurrency(realPreviewGateResult.requestedCostUsd)}
              </span>
              <span>
                {realPreviewGateResult.providerRequestAttempted
                  ? "Attempted"
                  : "Not attempted"}
              </span>
              <span>
                {realPreviewGateResult.submitEnabled ? "Enabled" : "Blocked"}
              </span>
            </div>
            <div className="data-list wide">
              {realPreviewGateResult.blockedReasonCodes.map((code) => (
                <span key={code}>{code}</span>
              ))}
            </div>
            {realSubmitGateAvailable && (
              <div className="action-row">
                <button
                  disabled={
                    isCheckingRealSubmitGate ||
                    !realPreviewGateResult ||
                    !realPreviewGateResult.submitEnabled
                  }
                  onClick={checkRealSubmitGate}
                  type="button"
                >
                  {isCheckingRealSubmitGate
                    ? "Checking submit..."
                    : "Check submit gate"}
                </button>
              </div>
            )}
          </div>
        )}
        {realSubmitGateError && (
          <div className="form-status tone-danger">
            Real submit gate failed: {realSubmitGateError}
          </div>
        )}
        {realSubmitGateResult && (
          <div className="table compact">
            <div className="table-row table-head">
              <span>Real submit gate</span>
              <span>Status</span>
              <span>Provider order</span>
              <span>Provider call</span>
              <span>Accepted</span>
            </div>
            <div className="table-row">
              <span>
                <strong>{realSubmitGateResult.previewId}</strong>
                <span>{realSubmitGateResult.idempotencyKey}</span>
              </span>
              <span>
                <StatusChip label={realSubmitGateResult.status} tone="danger" />
              </span>
              <span>{realSubmitGateResult.providerOrderId ?? "None"}</span>
              <span>
                {realSubmitGateResult.providerRequestAttempted
                  ? "Attempted"
                  : "Not attempted"}
              </span>
              <span>
                {realSubmitGateResult.submitAccepted ? "Accepted" : "Blocked"}
              </span>
            </div>
            <div className="data-list wide">
              {realSubmitGateResult.blockedReasonCodes.map((code) => (
                <span key={code}>{code}</span>
              ))}
            </div>
          </div>
        )}
        {simulationPreviews.length === 0 ? (
          <EmptyState label="No simulated prediction market previews have been saved yet." />
        ) : (
          <div className="table compact">
            <div className="table-row table-head">
              <span>Preview</span>
              <span>Order</span>
              <span>Fill</span>
              <span>Risk</span>
              <span>Scenarios</span>
              <span>Status</span>
            </div>
            {simulationPreviews.map((preview) => (
              <div className="table-row" key={preview.id}>
                <span>
                  <strong>{preview.outcomeLabel}</strong>
                  <span>{preview.marketQuestion}</span>
                </span>
                <span>
                  {preview.side} {preview.size} @{" "}
                  {formatPredictionMarketPrice(preview.limitPrice)}
                </span>
                <span>
                  {preview.estimatedFilledSize} filled
                  <span>
                    Avg{" "}
                    {formatPredictionMarketPrice(preview.estimatedFillPrice)}
                  </span>
                </span>
                <span>
                  Cost {formatCurrency(preview.estimatedCostUsd)}
                  <span>Max loss {formatCurrency(preview.maxLossUsd)}</span>
                </span>
                <span>
                  Win {formatCurrency(preview.scenarioIfWinUsd)}
                  <span>Lose {formatCurrency(preview.scenarioIfLoseUsd)}</span>
                </span>
                <span className="status-stack">
                  <StatusChip
                    label={preview.simulationOnly ? "simulation" : "live"}
                    tone={preview.simulationOnly ? "good" : "danger"}
                  />
                  {preview.warnings.length > 0 && (
                    <StatusChip label="warnings" tone="warn" />
                  )}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Positions</h3>
            <p className="body-copy">
              Prediction-market positions stay separate from stock and cash
              portfolio snapshots.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={positionsResponse?.source ?? "static_policy_gate"}
              tone="neutral"
            />
            <StatusChip
              label={formatCredentialStatus(
                positionsResponse?.syncStatus ?? "not_configured",
              )}
              tone="warn"
            />
            <StatusChip
              label={`${positions.length} positions`}
              tone="neutral"
            />
          </div>
        </div>
        <div className="action-row">
          <button
            disabled={isCheckingPositionSyncGate}
            onClick={checkPositionSyncGate}
            type="button"
          >
            {isCheckingPositionSyncGate
              ? "Checking sync..."
              : "Check sync gate"}
          </button>
        </div>
        {positionSyncGateError && (
          <div className="form-status tone-danger">
            Position sync gate failed: {positionSyncGateError}
          </div>
        )}
        {positionSyncGateResult && (
          <div className="stack">
            <div className="table compact">
              <div className="table-row table-head">
                <span>Position sync gate</span>
                <span>Status</span>
                <span>Provider call</span>
                <span>Worker job</span>
                <span>Accepted</span>
              </div>
              <div className="table-row">
                <span>
                  <strong>{positionSyncGateResult.id}</strong>
                  <span>{positionSyncGateResult.source}</span>
                </span>
                <span>
                  <StatusChip
                    label={positionSyncGateResult.syncStatus}
                    tone="danger"
                  />
                </span>
                <span>
                  {positionSyncGateResult.providerRequestAttempted
                    ? "Attempted"
                    : "Not attempted"}
                </span>
                <span>
                  {positionSyncGateResult.workerJobQueued
                    ? "Queued"
                    : "Not queued"}
                </span>
                <span>
                  {positionSyncGateResult.syncAccepted ? "Accepted" : "Blocked"}
                </span>
              </div>
            </div>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Gate</span>
                <span>Status</span>
                <span>Required</span>
              </div>
              {positionSyncGateResult.checks.map((check) => (
                <div className="table-row" key={check.id}>
                  <span>{check.label}</span>
                  <span>
                    <StatusChip
                      label={formatCredentialStatus(check.status)}
                      tone={check.status === "blocked" ? "danger" : "warn"}
                    />
                  </span>
                  <span>{check.requiredBeforeSync ? "Yes" : "No"}</span>
                </div>
              ))}
            </div>
            <div className="data-list wide">
              {positionSyncGateResult.blockedReasonCodes.map((code) => (
                <span key={code}>{code}</span>
              ))}
            </div>
          </div>
        )}
        <div className="data-list wide">
          {positionGroups.map((group) => (
            <span key={group.status}>
              {formatCredentialStatus(group.status)} {group.count}
            </span>
          ))}
        </div>
        {positionsResponse?.warnings.length ? (
          <div className="data-list wide">
            {positionsResponse.warnings.map((warning) => (
              <span key={warning}>{warning}</span>
            ))}
          </div>
        ) : null}
        {!positionsResponse ? (
          <EmptyState label="Polymarket position metadata is not available for this account." />
        ) : positions.length === 0 ? (
          <EmptyState label="No Polymarket positions are synced for this account." />
        ) : (
          <div className="stack">
            {positionStatusOrder.map((status) => {
              const statusPositions = positions.filter(
                (position) => position.status === status,
              );
              if (statusPositions.length === 0) {
                return null;
              }

              return (
                <div className="table compact" key={status}>
                  <div className="table-row table-head">
                    <span>{formatCredentialStatus(status)}</span>
                    <span>Quantity</span>
                    <span>Basis</span>
                    <span>Value</span>
                    <span>P/L</span>
                    <span>Resolution</span>
                  </div>
                  {statusPositions.map((position) => (
                    <div className="table-row" key={position.id}>
                      <span>
                        <strong>{position.outcomeLabel}</strong>
                        <span>{position.marketQuestion}</span>
                      </span>
                      <span>{position.quantity}</span>
                      <span>
                        {formatNullableCurrency(position.costBasisUsd)}
                        <span>
                          Avg{" "}
                          {formatPredictionMarketPrice(
                            position.averageEntryPrice,
                          )}
                        </span>
                      </span>
                      <span>
                        {formatNullableCurrency(
                          position.currentEstimatedValueUsd,
                        )}
                        <span>
                          {position.redeemableUsd !== null
                            ? `Redeemable ${formatNullableCurrency(
                                position.redeemableUsd,
                              )}`
                            : `Price ${formatPredictionMarketPrice(
                                position.currentPrice,
                              )}`}
                        </span>
                      </span>
                      <span>
                        {formatNullableCurrency(position.unrealizedPnlUsd)}
                        <span>
                          Realized{" "}
                          {formatNullableCurrency(position.realizedPnlUsd)}
                        </span>
                      </span>
                      <span className="status-stack">
                        <StatusChip
                          label={position.resolutionStatus}
                          tone={getPredictionMarketPositionTone(
                            position.status,
                          )}
                        />
                        {position.warnings.length > 0 && (
                          <StatusChip label="warnings" tone="warn" />
                        )}
                      </span>
                    </div>
                  ))}
                </div>
              );
            })}
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Real Orders</h3>
            <p className="body-copy">
              Inspect real Polymarket order records separately from simulated
              previews. Cancel and reconcile actions stay hidden until live
              submission and reconciliation are implemented.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={realOrdersResponse?.source ?? "static_policy_gate"}
              tone="neutral"
            />
            <StatusChip label={`${realOrders.length} orders`} tone="neutral" />
          </div>
        </div>
        {!realOrdersResponse ? (
          <EmptyState label="Real Polymarket order metadata is not available for this account." />
        ) : realOrders.length === 0 ? (
          <EmptyState label="No real Polymarket orders exist because live submission is still blocked." />
        ) : (
          <div className="table compact">
            <div className="table-row table-head">
              <span>Order</span>
              <span>Requested</span>
              <span>Filled</span>
              <span>Provider</span>
              <span>Status</span>
              <span>Reconcile</span>
            </div>
            {realOrders.map((order) => (
              <div className="table-row" key={order.id}>
                <span>
                  <strong>{order.outcomeLabel}</strong>
                  <span>{order.marketQuestion}</span>
                </span>
                <span>
                  {order.side} {order.size} @{" "}
                  {formatPredictionMarketPrice(order.limitPrice)}
                </span>
                <span>
                  {order.filledSize}
                  <span>
                    Avg {formatPredictionMarketPrice(order.averageFillPrice)}
                  </span>
                </span>
                <span>{order.providerOrderId ?? "Not assigned"}</span>
                <span>
                  <StatusChip
                    label={order.status}
                    tone={getPredictionMarketRealOrderTone(order.status)}
                  />
                </span>
                <span>
                  {formatCredentialStatus(order.reconciliationStatus)}
                </span>
              </div>
            ))}
          </div>
        )}
        <div className="action-row">
          <button
            disabled={isCheckingRealCancelGate}
            onClick={checkRealCancelGate}
            type="button"
          >
            {isCheckingRealCancelGate
              ? "Checking cancel..."
              : "Check cancel gate"}
          </button>
        </div>
        {realCancelGateError && (
          <div className="form-status tone-danger">
            Real order cancel gate failed: {realCancelGateError}
          </div>
        )}
        {realCancelGateResult && (
          <div className="stack">
            <div className="table compact">
              <div className="table-row table-head">
                <span>Cancel gate</span>
                <span>Status</span>
                <span>Provider call</span>
                <span>Accepted</span>
              </div>
              <div className="table-row">
                <span>
                  <strong>{realCancelGateResult.orderId}</strong>
                  <span>{realCancelGateResult.source}</span>
                </span>
                <span>
                  <StatusChip
                    label={realCancelGateResult.status}
                    tone="danger"
                  />
                </span>
                <span>
                  {realCancelGateResult.providerRequestAttempted
                    ? "Attempted"
                    : "Not attempted"}
                </span>
                <span>
                  {realCancelGateResult.cancelAccepted ? "Accepted" : "Blocked"}
                </span>
              </div>
            </div>
            <div className="data-list wide">
              {realCancelGateResult.blockedReasonCodes.map((code) => (
                <span key={code}>{code}</span>
              ))}
            </div>
            <div className="data-list wide">
              {realCancelGateResult.blockedReasons.map((reason) => (
                <span key={reason}>{reason}</span>
              ))}
            </div>
          </div>
        )}
        <div className="action-row">
          <button
            disabled={isCheckingRealReconciliationGate}
            onClick={checkRealReconciliationGate}
            type="button"
          >
            {isCheckingRealReconciliationGate
              ? "Checking reconcile..."
              : "Check reconciliation gate"}
          </button>
        </div>
        {realReconciliationGateError && (
          <div className="form-status tone-danger">
            Real order reconciliation gate failed: {realReconciliationGateError}
          </div>
        )}
        {realReconciliationGateResult && (
          <div className="stack">
            <div className="table compact">
              <div className="table-row table-head">
                <span>Reconciliation gate</span>
                <span>Status</span>
                <span>Provider call</span>
                <span>Worker job</span>
                <span>Accepted</span>
              </div>
              <div className="table-row">
                <span>
                  <strong>{realReconciliationGateResult.id}</strong>
                  <span>{realReconciliationGateResult.source}</span>
                </span>
                <span>
                  <StatusChip
                    label={realReconciliationGateResult.reconciliationStatus}
                    tone="danger"
                  />
                </span>
                <span>
                  {realReconciliationGateResult.providerRequestAttempted
                    ? "Attempted"
                    : "Not attempted"}
                </span>
                <span>
                  {realReconciliationGateResult.workerJobQueued
                    ? "Queued"
                    : "Not queued"}
                </span>
                <span>
                  {realReconciliationGateResult.reconciliationAccepted
                    ? "Accepted"
                    : "Blocked"}
                </span>
              </div>
            </div>
            <div className="data-list wide">
              {realReconciliationGateResult.blockedReasonCodes.map((code) => (
                <span key={code}>{code}</span>
              ))}
            </div>
            <div className="data-list wide">
              {realReconciliationGateResult.blockedReasons.map((reason) => (
                <span key={reason}>{reason}</span>
              ))}
            </div>
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Market Discovery</h3>
            <p className="body-copy">
              Search static sample markets through the account-scoped API. Live
              Polymarket data ingestion and persistence are separate follow-up
              slices.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={searchResponse?.source ?? "static_sample"}
              tone="neutral"
            />
            <StatusChip
              label={
                searchResponse?.rawPayloadStored
                  ? "Raw payload stored"
                  : "Metadata only"
              }
              tone="good"
            />
          </div>
        </div>
        <form className="credential-form" onSubmit={submitSearch}>
          <label>
            Search
            <input
              onChange={(event) => setQuery(event.target.value)}
              placeholder="fed, AI, inflation, crypto"
              value={query}
            />
          </label>
          <label>
            Status
            <select
              onChange={(event) =>
                setStatusFilter(
                  event.target.value as PredictionMarketStatus | "all",
                )
              }
              value={statusFilter}
            >
              <option value="all">All</option>
              <option value="open">Open</option>
              <option value="closed">Closed</option>
              <option value="resolved">Resolved</option>
            </select>
          </label>
          <label>
            Category
            <input
              onChange={(event) => setCategoryFilter(event.target.value)}
              placeholder="Macro, Technology, Crypto"
              value={categoryFilter}
            />
          </label>
          <label>
            Tag
            <input
              onChange={(event) => setTagFilter(event.target.value)}
              placeholder="rates, policy, etf"
              value={tagFilter}
            />
          </label>
          <label>
            Min volume
            <input
              min="0"
              onChange={(event) => setMinVolumeFilter(event.target.value)}
              placeholder="1000000"
              step="10000"
              type="number"
              value={minVolumeFilter}
            />
          </label>
          <label>
            Min liquidity
            <input
              min="0"
              onChange={(event) => setMinLiquidityFilter(event.target.value)}
              placeholder="50000"
              step="1000"
              type="number"
              value={minLiquidityFilter}
            />
          </label>
          <label>
            Close after
            <input
              onChange={(event) => setCloseAfterFilter(event.target.value)}
              type="date"
              value={closeAfterFilter}
            />
          </label>
          <label>
            Close before
            <input
              onChange={(event) => setCloseBeforeFilter(event.target.value)}
              type="date"
              value={closeBeforeFilter}
            />
          </label>
          <div className="action-row">
            <button disabled={isSearching} type="submit">
              {isSearching ? "Searching..." : "Search markets"}
            </button>
          </div>
        </form>
        {searchError && (
          <div className="form-status tone-danger">
            Search failed: {searchError}
          </div>
        )}
        {watchlistError && (
          <div className="form-status tone-danger">
            Watchlist failed: {watchlistError}
          </div>
        )}
        {markets.length === 0 ? (
          <EmptyState label="No prediction markets matched the current filters." />
        ) : (
          <div className="table compact">
            <div className="table-row table-head">
              <span>Market</span>
              <span>Category</span>
              <span>Outcomes</span>
              <span>Liquidity</span>
              <span>Status</span>
              <span>Watch</span>
              <span>Detail</span>
            </div>
            {markets.map((market) => (
              <div className="table-row" key={market.marketId}>
                <span>
                  <strong>{market.marketQuestion}</strong>
                  <span>{market.eventTitle}</span>
                </span>
                <span>{market.category}</span>
                <span>
                  {market.outcomes
                    .map(
                      (outcome) =>
                        `${outcome.label} ${formatPredictionMarketPrice(
                          outcome.price,
                        )}`,
                    )
                    .join(" / ")}
                </span>
                <span>{formatCurrency(market.liquidityUsd)}</span>
                <span className="status-stack">
                  <StatusChip
                    label={market.status}
                    tone={getPredictionMarketStatusTone(market.status)}
                  />
                  <StatusChip label={market.dataStatus} tone="neutral" />
                </span>
                <span>
                  <button
                    className="secondary-action"
                    disabled={watchlistActionMarketId === market.marketId}
                    onClick={() => void toggleWatchlist(market.marketId)}
                    type="button"
                  >
                    {watchlistActionMarketId === market.marketId
                      ? "Saving"
                      : watchlistedMarketIds.has(market.marketId)
                        ? "Unwatch"
                        : "Watch"}
                  </button>
                </span>
                <span>
                  <button
                    className="secondary-action"
                    disabled={loadingMarketId === market.marketId}
                    onClick={() => void loadDetail(market.marketId)}
                    type="button"
                  >
                    {loadingMarketId === market.marketId
                      ? "Loading"
                      : "View detail"}
                  </button>
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Watchlist</h3>
            <p className="body-copy">
              Track markets for this platform account. Items are process-memory
              only until watchlist persistence is added.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={watchlistResponse?.source ?? "memory"}
              tone="neutral"
            />
            <StatusChip
              label={`${watchlistItems.length} tracked`}
              tone="good"
            />
            <StatusChip
              label={
                staleWatchlistItems.length === 0
                  ? "fresh data"
                  : `${staleWatchlistItems.length} stale`
              }
              tone={staleWatchlistItems.length === 0 ? "good" : "warn"}
            />
          </div>
        </div>
        {watchlistItems.length === 0 ? (
          <EmptyState label="No prediction markets are on this account watchlist." />
        ) : (
          <div className="stack">
            <div className="table compact">
              <div className="table-row table-head">
                <span>Market</span>
                <span>Category</span>
                <span>Best prices</span>
                <span>Status</span>
                <span>Data</span>
                <span>Research</span>
                <span>Action</span>
              </div>
              {watchlistItems.map((item) => (
                <div className="table-row" key={item.id}>
                  <span>
                    <strong>{item.market.marketQuestion}</strong>
                    <span>{item.market.eventTitle}</span>
                  </span>
                  <span>{item.market.category}</span>
                  <span>
                    {item.market.outcomes
                      .map(
                        (outcome) =>
                          `${outcome.label} ${formatPredictionMarketPrice(
                            outcome.price,
                          )}`,
                      )
                      .join(" / ")}
                  </span>
                  <span>
                    <StatusChip
                      label={item.market.status}
                      tone={getPredictionMarketStatusTone(item.market.status)}
                    />
                  </span>
                  <span className="status-stack">
                    <StatusChip
                      label={item.market.dataStatus}
                      tone={getPredictionMarketDataStatusTone(
                        item.market.dataStatus,
                      )}
                    />
                    <span>{item.market.lastSyncedAt}</span>
                  </span>
                  <span>
                    <strong>
                      {formatPredictionMarketProbability(
                        item.probabilityEstimate,
                      )}
                    </strong>
                    <span>{item.confidence ?? "No confidence"}</span>
                    {item.tags.length > 0 && (
                      <span>{item.tags.join(", ")}</span>
                    )}
                  </span>
                  <span>
                    <button
                      className="secondary-action"
                      disabled={watchlistActionMarketId === item.marketId}
                      onClick={() => void toggleWatchlist(item.marketId)}
                      type="button"
                    >
                      {watchlistActionMarketId === item.marketId
                        ? "Saving"
                        : "Remove"}
                    </button>
                  </span>
                </div>
              ))}
            </div>
            {selectedResearchItem && (
              <form className="credential-form" onSubmit={submitResearch}>
                <label>
                  Research market
                  <select
                    onChange={(event) =>
                      setResearchMarketId(event.target.value)
                    }
                    value={selectedResearchItem.marketId}
                  >
                    {watchlistItems.map((item) => (
                      <option key={item.marketId} value={item.marketId}>
                        {item.market.marketQuestion}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Tags
                  <input
                    onChange={(event) => setResearchTags(event.target.value)}
                    placeholder="macro, rates"
                    value={researchTags}
                  />
                </label>
                <label>
                  Probability estimate (%)
                  <input
                    max="100"
                    min="0"
                    onChange={(event) =>
                      setResearchProbability(event.target.value)
                    }
                    placeholder="45"
                    step="1"
                    type="number"
                    value={researchProbability}
                  />
                </label>
                <label>
                  Confidence
                  <select
                    onChange={(event) =>
                      setResearchConfidence(
                        event.target.value as
                          PredictionMarketResearchConfidence | "",
                      )
                    }
                    value={researchConfidence}
                  >
                    <option value="">No confidence</option>
                    <option value="low">Low</option>
                    <option value="medium">Medium</option>
                    <option value="high">High</option>
                  </select>
                </label>
                <label>
                  Note
                  <input
                    onChange={(event) => setResearchNote(event.target.value)}
                    placeholder="Internal note"
                    value={researchNote}
                  />
                </label>
                <label>
                  Thesis
                  <input
                    onChange={(event) => setResearchThesis(event.target.value)}
                    placeholder="Why this market matters"
                    value={researchThesis}
                  />
                </label>
                <div className="action-row">
                  <button disabled={isSavingResearch} type="submit">
                    {isSavingResearch ? "Saving..." : "Save research"}
                  </button>
                </div>
              </form>
            )}
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Market Detail</h3>
            <p className="body-copy">
              Detail is served from the same static account-scoped adapter and
              keeps raw provider payloads out of the browser.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={detailResponse?.source ?? "static_sample"}
              tone="neutral"
            />
            <StatusChip label="Read-only" tone="good" />
            {selectedMarket && (
              <button
                className="secondary-action"
                disabled={isCheckingMetadataSyncGate}
                onClick={() => void checkMetadataSyncGate()}
                type="button"
              >
                {isCheckingMetadataSyncGate
                  ? "Checking sync"
                  : "Check metadata sync"}
              </button>
            )}
          </div>
        </div>
        {detailError && (
          <div className="form-status tone-danger">
            Detail failed: {detailError}
          </div>
        )}
        {metadataSyncGateError && (
          <div className="form-status tone-danger">
            Metadata sync gate failed: {metadataSyncGateError}
          </div>
        )}
        {!selectedMarket ? (
          <EmptyState label="Select a market to inspect provider identifiers and outcomes." />
        ) : (
          <div className="stack">
            {selectedMetadataSyncGate && (
              <div className="stack">
                <div className="table compact">
                  <div className="table-row table-head">
                    <span>Metadata sync gate</span>
                    <span>Status</span>
                    <span>Provider call</span>
                    <span>Worker job</span>
                    <span>Accepted</span>
                  </div>
                  <div className="table-row">
                    <span>
                      <strong>{selectedMetadataSyncGate.marketId}</strong>
                      <span>{selectedMetadataSyncGate.source}</span>
                    </span>
                    <span>
                      <StatusChip
                        label={selectedMetadataSyncGate.syncStatus}
                        tone="danger"
                      />
                    </span>
                    <span>
                      {selectedMetadataSyncGate.providerRequestAttempted
                        ? "Attempted"
                        : "Not attempted"}
                    </span>
                    <span>
                      {selectedMetadataSyncGate.workerJobQueued
                        ? "Queued"
                        : "Not queued"}
                    </span>
                    <span>
                      {selectedMetadataSyncGate.syncAccepted
                        ? "Accepted"
                        : "Blocked"}
                    </span>
                  </div>
                </div>
                <div className="data-list wide">
                  {selectedMetadataSyncGate.blockedReasonCodes.map((code) => (
                    <span key={code}>{code}</span>
                  ))}
                </div>
              </div>
            )}
            <div className="metric-grid">
              <Metric label="Market" value={selectedMarket.marketId} />
              <Metric label="Condition" value={selectedMarket.conditionId} />
              <Metric label="Close" value={selectedMarket.closeTime ?? "n/a"} />
              <Metric
                label="Resolution"
                value={
                  <StatusChip
                    label={formatCredentialStatus(
                      selectedMarket.resolutionStatus,
                    )}
                    tone={getPredictionMarketResolutionTone(
                      selectedMarket.resolutionStatus,
                    )}
                  />
                }
              />
              <Metric
                label="Resolved outcome"
                value={selectedMarket.resolvedOutcomeLabel ?? "Pending"}
              />
              <Metric
                label="Volume"
                value={formatCurrency(selectedMarket.volumeUsd)}
              />
            </div>
            <div className="data-list wide">
              <span>{selectedMarket.marketQuestion}</span>
              <span>Event: {selectedMarket.eventTitle}</span>
              <span>Slug: {selectedMarket.marketSlug}</span>
              <span>
                Resolution source: {selectedMarket.resolutionSource ?? "n/a"}
              </span>
              <span>
                Resolution checked:{" "}
                {selectedMarket.resolutionCheckedAt ?? "Not checked"}
              </span>
              <span>
                Resolved token: {selectedMarket.resolvedOutcomeTokenId ?? "n/a"}
              </span>
              <span>Tags: {selectedMarket.tags.join(", ")}</span>
            </div>
            {relatedMarkets.length > 0 && (
              <div className="table compact">
                <div className="table-row table-head">
                  <span>Related market</span>
                  <span>Status</span>
                  <span>Liquidity</span>
                  <span>Detail</span>
                </div>
                {relatedMarkets.map((market) => (
                  <div className="table-row" key={market.marketId}>
                    <span>
                      <strong>{market.marketQuestion}</strong>
                      <span>{market.marketSlug}</span>
                    </span>
                    <span>
                      <StatusChip
                        label={market.status}
                        tone={getPredictionMarketStatusTone(market.status)}
                      />
                    </span>
                    <span>{formatCurrency(market.liquidityUsd)}</span>
                    <span>
                      <button
                        className="secondary-action"
                        disabled={loadingMarketId === market.marketId}
                        onClick={() => void loadDetail(market.marketId)}
                        type="button"
                      >
                        {loadingMarketId === market.marketId
                          ? "Loading"
                          : "Open"}
                      </button>
                    </span>
                  </div>
                ))}
              </div>
            )}
            <div className="table compact">
              <div className="table-row table-head">
                <span>Outcome</span>
                <span>Token ID</span>
                <span>Price</span>
              </div>
              {selectedMarket.outcomes.map((outcome) => (
                <div className="table-row" key={outcome.outcomeTokenId}>
                  <span>{outcome.label}</span>
                  <span>{outcome.outcomeTokenId}</span>
                  <span>{formatPredictionMarketPrice(outcome.price)}</span>
                </div>
              ))}
            </div>
            <div className="panel-heading">
              <div>
                <h3>Orderbook Snapshot</h3>
                <p className="body-copy">
                  Static normalized quotes for this market. Live REST polling
                  and worker sync remain separate follow-up slices.
                </p>
              </div>
              <div className="status-stack">
                {selectedOrderbook && (
                  <StatusChip label={selectedOrderbook.source} tone="neutral" />
                )}
                <button
                  className="secondary-action"
                  disabled={
                    loadingOrderbookMarketId === selectedMarket.marketId
                  }
                  onClick={() => void refreshOrderbook(selectedMarket.marketId)}
                  type="button"
                >
                  {loadingOrderbookMarketId === selectedMarket.marketId
                    ? "Refreshing"
                    : "Refresh orderbook"}
                </button>
                <button
                  className="secondary-action"
                  disabled={isCheckingOrderbookSyncGate}
                  onClick={() => void checkOrderbookSyncGate()}
                  type="button"
                >
                  {isCheckingOrderbookSyncGate
                    ? "Checking sync"
                    : "Check sync gate"}
                </button>
              </div>
            </div>
            {orderbookError && (
              <div className="form-status tone-danger">
                Orderbook failed: {orderbookError}
              </div>
            )}
            {orderbookSyncGateError && (
              <div className="form-status tone-danger">
                Orderbook sync gate failed: {orderbookSyncGateError}
              </div>
            )}
            {orderbookSyncGateResult && (
              <div className="stack">
                <div className="table compact">
                  <div className="table-row table-head">
                    <span>Orderbook sync gate</span>
                    <span>Status</span>
                    <span>Provider call</span>
                    <span>Worker job</span>
                    <span>Accepted</span>
                  </div>
                  <div className="table-row">
                    <span>
                      <strong>{orderbookSyncGateResult.marketId}</strong>
                      <span>{orderbookSyncGateResult.source}</span>
                    </span>
                    <span>
                      <StatusChip
                        label={orderbookSyncGateResult.syncStatus}
                        tone="danger"
                      />
                    </span>
                    <span>
                      {orderbookSyncGateResult.providerRequestAttempted
                        ? "Attempted"
                        : "Not attempted"}
                    </span>
                    <span>
                      {orderbookSyncGateResult.workerJobQueued
                        ? "Queued"
                        : "Not queued"}
                    </span>
                    <span>
                      {orderbookSyncGateResult.syncAccepted
                        ? "Accepted"
                        : "Blocked"}
                    </span>
                  </div>
                </div>
                <div className="data-list wide">
                  {orderbookSyncGateResult.blockedReasonCodes.map((code) => (
                    <span key={code}>{code}</span>
                  ))}
                </div>
              </div>
            )}
            {!selectedOrderbook ? (
              <EmptyState label="Refresh the selected market to inspect normalized bid, ask, depth, and price history." />
            ) : (
              <div className="table compact">
                <div className="table-row table-head">
                  <span>Outcome</span>
                  <span>Bid / Ask</span>
                  <span>Mid / Spread</span>
                  <span>Depth</span>
                  <span>History</span>
                  <span>Data</span>
                </div>
                {selectedOrderbook.outcomes.map((outcome) => (
                  <div className="table-row" key={outcome.outcomeTokenId}>
                    <span>
                      <strong>{outcome.label}</strong>
                      <span>{outcome.outcomeTokenId}</span>
                    </span>
                    <span>
                      {formatPredictionMarketPrice(outcome.bestBid)}
                      {" / "}
                      {formatPredictionMarketPrice(outcome.bestAsk)}
                    </span>
                    <span>
                      {formatPredictionMarketPrice(outcome.midpoint)}
                      {" / "}
                      {formatPredictionMarketPrice(outcome.spread)}
                    </span>
                    <span>{formatCurrency(outcome.depthUsd)}</span>
                    <span>
                      {outcome.priceHistory.length === 0
                        ? "No history"
                        : outcome.priceHistory
                            .map((point) =>
                              formatPredictionMarketPrice(point.price),
                            )
                            .join(" -> ")}
                    </span>
                    <span className="status-stack">
                      <StatusChip
                        label={outcome.dataStatus}
                        tone={getPredictionMarketDataStatusTone(
                          outcome.dataStatus,
                        )}
                      />
                      <span>{outcome.lastSyncedAt}</span>
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Polymarket Capability Map</h3>
            <p className="body-copy">
              These are provider capabilities exposed by the backend registry.
              Order submission and credential storage are intentionally absent
              in this first slice.
            </p>
          </div>
          <a
            className="secondary-action"
            href={polymarketSetup.officialDocsUrl}
            rel="noreferrer"
            target="_blank"
          >
            Open docs
          </a>
        </div>
        {polymarketSetup.capabilities.length === 0 ? (
          <EmptyState label="No prediction market capabilities are registered yet." />
        ) : (
          <div className="table compact">
            <div className="table-row table-head">
              <span>Capability</span>
              <span>Status</span>
            </div>
            {polymarketSetup.capabilities.map((capability) => (
              <div className="table-row" key={capability}>
                <span>{predictionMarketCapabilityLabels[capability]}</span>
                <span>
                  <StatusChip label="Read-only" tone="good" />
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Activation Guardrails</h3>
            <p className="body-copy">
              Real Polymarket order workflows remain out of scope until these
              constraints are resolved.
            </p>
          </div>
          <StatusChip label="Execution blocked" tone="danger" />
        </div>
        <div className="table compact">
          <div className="table-row table-head">
            <span>Step</span>
            <span>Requirement</span>
          </div>
          {polymarketSetup.setupSteps.map((step, index) => (
            <div className="table-row" key={step}>
              <span>{index + 1}</span>
              <span>{step}</span>
            </div>
          ))}
        </div>
        {polymarketSetup.limitations.length > 0 && (
          <div className="status-stack">
            {polymarketSetup.limitations.map((limitation) => (
              <StatusChip key={limitation} label={limitation} tone="warn" />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

function ResearchManagementScreen({
  account,
  backtests,
  connectedAccount,
  isPollingProgress,
  jobs,
  onCreateSingleStockStrategy,
  onCreateTwoStockStrategy,
  onNavigate,
  profile,
  progressLastUpdatedAt,
  progressPollError,
  strategies,
  token,
}: {
  account?: PlatformAccountView;
  backtests: Backtest[];
  connectedAccount?: ConnectedAccount;
  isPollingProgress: boolean;
  jobs: Job[];
  onCreateSingleStockStrategy: (
    input: SingleStockBuilderInput,
  ) => Promise<boolean>;
  onCreateTwoStockStrategy: (input: TwoStockBuilderInput) => Promise<boolean>;
  onNavigate: (screen: ScreenId) => void;
  profile: UserProfile;
  progressLastUpdatedAt: string;
  progressPollError: string;
  strategies: Strategy[];
  token?: string | null;
}) {
  const [selectedStrategyVersionId, setSelectedStrategyVersionId] =
    useState("");
  const [sortBy, setSortBy] = useState<ComparisonSort>("totalReturnPct");
  const [statusFilter, setStatusFilter] = useState<JobStatus | "all">(
    "completed",
  );
  const [singleBuilder, setSingleBuilder] = useState({
    name: "AAPL vs Cash Momentum",
    symbol: "AAPL",
    source: "MANUAL" as Strategy["source"],
    cashBufferPct: "5",
    maxStockAllocationPct: "95",
    entryMovingAverageDays: "50",
    exitMovingAverageDays: "50",
    rebalanceDriftThresholdPct: "5",
    thesis: "Hold the core position while the trend remains intact.",
    cadence: "long_term" as const,
    reviewDate: "2026-12-31",
    targetUnit: "price" as const,
    targetRangeMin: "180",
    targetRangeMax: "220",
    sentimentTriggers: "thesis_invalidated",
    conditionTriggers: "price_below_exit_average",
    positionSizePct: "10",
    exitPlan: "price_below_moving_average",
  });
  const [twoBuilder, setTwoBuilder] = useState({
    name: "AAPL MSFT Relative Strength",
    primarySymbol: "AAPL",
    secondarySymbol: "MSFT",
    source: "MANUAL" as Strategy["source"],
    cashBufferPct: "5",
    primaryStockAllocationPct: "50",
    secondaryStockAllocationPct: "45",
    targetCashAllocationPct: "5",
    relativeStrengthLookbackDays: "63",
    cashDefenseMovingAverageDays: "100",
    rebalanceDriftThresholdPct: "5",
    thesis:
      "Rotate between the stronger stock while cash defense remains intact.",
    cadence: "weekly" as const,
    reviewDate: "2026-12-31",
    targetUnit: "price" as const,
    targetRangeMin: "180",
    targetRangeMax: "220",
    sentimentTriggers: "relative_strength_invalidated",
    conditionTriggers: "cash_defense_triggered",
    exitPlan: "cash_defense_price_below_moving_average",
  });
  const [builderError, setBuilderError] = useState("");
  const [isSavingDraft, setIsSavingDraft] = useState(false);
  const [draftSaved, setDraftSaved] = useState(false);
  const [activeResearchView, setActiveResearchView] = useState<
    "review" | "create" | "analyze" | "jobs"
  >("review");

  useEffect(() => {
    if (
      strategies.length > 0 &&
      !strategies.some(
        (strategy) => strategy.strategyVersionId === selectedStrategyVersionId,
      )
    ) {
      setSelectedStrategyVersionId(strategies[0]?.strategyVersionId ?? "");
    }
  }, [selectedStrategyVersionId, strategies]);

  const selectedStrategy =
    strategies.find(
      (strategy) => strategy.strategyVersionId === selectedStrategyVersionId,
    ) ?? strategies[0];
  const selectedDecision = selectedStrategy
    ? buildDecisionSummary(selectedStrategy, connectedAccount)
    : undefined;
  const validatedCount = strategies.filter(
    (strategy) => getStrategyValidationStatus(strategy) === "validated",
  ).length;
  const completedBacktests = backtests.filter(
    (backtest) => backtest.status === "completed",
  ).length;

  const comparisons = useMemo(() => {
    const ranked = backtests
      .map((backtest) => {
        const strategy = strategies.find(
          (candidate) => candidate.strategyId === backtest.strategyId,
        );
        const confidenceScore = strategy?.latestConfidence.score ?? 0;
        return {
          rank: 1,
          backtest,
          strategy,
          confidenceScore,
          confidenceLabel: strategy?.latestConfidence.label ?? "LOW",
          warnings: [
            backtest.warning,
            ...(strategy?.latestConfidence.limitations ?? []),
          ],
        };
      })
      .filter((comparison) =>
        statusFilter === "all"
          ? true
          : comparison.backtest.status === statusFilter,
      )
      .sort(
        (left, right) =>
          comparisonMetric(right, sortBy) - comparisonMetric(left, sortBy),
      );

    return ranked.map((comparison, index) => ({
      ...comparison,
      rank: index + 1,
    }));
  }, [backtests, sortBy, statusFilter, strategies]);

  const selectedBacktest =
    comparisons.find(
      (comparison) =>
        comparison.backtest.strategyId === selectedStrategy?.strategyId,
    )?.backtest ??
    comparisons[0]?.backtest ??
    backtests[0];

  if (!selectedStrategy) {
    return (
      <div className="stack">
        <section className="surface">
          <h3>Research Workspace</h3>
          <p className="body-copy">
            No strategies are loaded for {account?.name ?? "this account"}.
          </p>
          <button type="button" onClick={() => onNavigate("strategy-builder")}>
            Create strategy
          </button>
        </section>
      </div>
    );
  }

  const activeResearchJobs = jobs.filter(
    (job) => job.status === "queued" || job.status === "running",
  );
  const failedResearchJobs = jobs.filter(
    (job) => job.status === "failed" || job.status === "cancelled",
  );
  const selectedValidationStatus =
    getStrategyValidationStatus(selectedStrategy);
  const researchPriorityItems: Array<{
    id: string;
    label: string;
    description: string;
    status: WorkflowReadinessItem["status"];
    statusLabel: string;
    actionLabel: string;
    targetScreen?: ScreenId;
    targetView?: typeof activeResearchView;
  }> = [
    {
      id: "strategy",
      label: "Strategy validation",
      description:
        selectedValidationStatus === "validated"
          ? `${selectedStrategy.name} has passed asset validation.`
          : `${selectedStrategy.name} still needs asset validation before promotion.`,
      status: selectedValidationStatus === "validated" ? "complete" : "blocked",
      statusLabel: selectedValidationStatus,
      actionLabel:
        selectedValidationStatus === "validated"
          ? "Review strategy"
          : "Open builder",
      targetScreen:
        selectedValidationStatus === "validated"
          ? "strategy-detail"
          : "strategy-builder",
    },
    {
      id: "decision",
      label: "Decision readiness",
      description: selectedDecision
        ? selectedDecision.orderIntentAllowed
          ? `${selectedDecision.action} decision can move toward preview.`
          : selectedDecision.riskCheckStatus === "blocked"
            ? selectedDecision.riskReasonCodes.join(", ")
            : `${selectedDecision.action} decision has no order intent yet.`
        : "Select a supported strategy and connected account to compute a decision.",
      status: selectedDecision?.orderIntentAllowed
        ? "complete"
        : selectedDecision?.riskCheckStatus === "blocked"
          ? "blocked"
          : "pending",
      statusLabel: selectedDecision?.orderIntentAllowed
        ? "eligible"
        : (selectedDecision?.riskCheckStatus ?? "not ready"),
      actionLabel: "Open decisions",
      targetScreen: "decision-workspace",
    },
    {
      id: "backtest",
      label: "Backtest evidence",
      description: selectedBacktest
        ? selectedBacktest.status === "completed"
          ? `${selectedBacktest.strategyName} has completed evidence for comparison.`
          : `${selectedBacktest.strategyName} is ${selectedBacktest.status}.`
        : "Run a deterministic backtest before ranking strategy candidates.",
      status: selectedBacktest
        ? selectedBacktest.status === "completed"
          ? "complete"
          : "pending"
        : "blocked",
      statusLabel: selectedBacktest?.status ?? "missing",
      actionLabel: selectedBacktest ? "Open analysis" : "Open jobs",
      targetView: selectedBacktest ? "analyze" : "jobs",
    },
    {
      id: "jobs",
      label: "Worker progress",
      description:
        failedResearchJobs.length > 0
          ? `${failedResearchJobs.length} failed job${failedResearchJobs.length === 1 ? "" : "s"} need review.`
          : activeResearchJobs.length > 0
            ? `${activeResearchJobs.length} research job${activeResearchJobs.length === 1 ? "" : "s"} still running.`
            : "No failed or active research jobs are blocking review.",
      status:
        failedResearchJobs.length > 0
          ? "error"
          : activeResearchJobs.length > 0
            ? "pending"
            : "complete",
      statusLabel:
        failedResearchJobs.length > 0
          ? `${failedResearchJobs.length} failed`
          : activeResearchJobs.length > 0
            ? `${activeResearchJobs.length} active`
            : "clear",
      actionLabel: "Open jobs",
      targetView: "jobs",
    },
  ];
  const researchPriorityReadyCount = researchPriorityItems.filter(
    (item) => item.status === "complete",
  ).length;
  const nextResearchPriorityItem =
    researchPriorityItems.find(
      (item) => item.status === "blocked" || item.status === "error",
    ) ??
    researchPriorityItems.find((item) => item.status === "pending");

  function openResearchPriorityItem(
    item: (typeof researchPriorityItems)[number],
  ) {
    if (item.targetView) {
      setActiveResearchView(item.targetView);
      return;
    }
    if (item.targetScreen) {
      onNavigate(item.targetScreen);
    }
  }

  function updateSingleBuilder(key: keyof typeof singleBuilder, value: string) {
    setSingleBuilder((current) => ({ ...current, [key]: value }));
    setBuilderError("");
    setDraftSaved(false);
  }

  function updateTwoBuilder(key: keyof typeof twoBuilder, value: string) {
    setTwoBuilder((current) => ({ ...current, [key]: value }));
    setBuilderError("");
    setDraftSaved(false);
  }

  async function submitSingleBuilder() {
    if (isSavingDraft) return;
    const symbol = singleBuilder.symbol.trim().toUpperCase();
    const cashBufferPct = Number(singleBuilder.cashBufferPct);
    const maxStockAllocationPct = Number(singleBuilder.maxStockAllocationPct);

    if (!/^[A-Z]{1,5}$/.test(symbol) || symbol === "CASH") {
      setBuilderError("Unsupported symbol");
      return;
    }
    if (maxStockAllocationPct > 100 - cashBufferPct) {
      setBuilderError("Cash buffer conflict");
      return;
    }

    setIsSavingDraft(true);
    setDraftSaved(false);
    const saved = await onCreateSingleStockStrategy({
      name: singleBuilder.name,
      symbol,
      source: singleBuilder.source,
      cashBufferPct,
      maxStockAllocationPct,
      entryMovingAverageDays: Number(singleBuilder.entryMovingAverageDays),
      exitMovingAverageDays: Number(singleBuilder.exitMovingAverageDays),
      rebalanceDriftThresholdPct: Number(
        singleBuilder.rebalanceDriftThresholdPct,
      ),
      thesis: singleBuilder.thesis,
      cadence: singleBuilder.cadence,
      reviewDate: singleBuilder.reviewDate || null,
      targetUnit: singleBuilder.targetUnit,
      targetRangeMin: Number(singleBuilder.targetRangeMin),
      targetRangeMax: Number(singleBuilder.targetRangeMax),
      sentimentTriggers: singleBuilder.sentimentTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      conditionTriggers: singleBuilder.conditionTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      positionSizePct: Number(singleBuilder.positionSizePct),
      exitPlan: singleBuilder.exitPlan
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
    });
    setIsSavingDraft(false);
    setDraftSaved(saved);
    if (!saved)
      setBuilderError("Could not save the draft. Check the error above.");
  }

  async function submitTwoBuilder() {
    if (isSavingDraft) return;
    const primarySymbol = twoBuilder.primarySymbol.trim().toUpperCase();
    const secondarySymbol = twoBuilder.secondarySymbol.trim().toUpperCase();
    const primaryStockAllocationPct = Number(
      twoBuilder.primaryStockAllocationPct,
    );
    const secondaryStockAllocationPct = Number(
      twoBuilder.secondaryStockAllocationPct,
    );
    const targetCashAllocationPct = Number(twoBuilder.targetCashAllocationPct);
    const cashBufferPct = Number(twoBuilder.cashBufferPct);

    if (
      !/^[A-Z]{1,5}$/.test(primarySymbol) ||
      !/^[A-Z]{1,5}$/.test(secondarySymbol) ||
      primarySymbol === "CASH" ||
      secondarySymbol === "CASH"
    ) {
      setBuilderError("Unsupported symbol");
      return;
    }
    if (primarySymbol === secondarySymbol) {
      setBuilderError("Use two distinct symbols");
      return;
    }
    if (
      primaryStockAllocationPct +
        secondaryStockAllocationPct +
        targetCashAllocationPct !==
      100
    ) {
      setBuilderError("Targets must sum to 100%");
      return;
    }
    if (targetCashAllocationPct < cashBufferPct) {
      setBuilderError("Cash target below buffer");
      return;
    }

    setIsSavingDraft(true);
    setDraftSaved(false);
    const saved = await onCreateTwoStockStrategy({
      name: twoBuilder.name,
      primarySymbol,
      secondarySymbol,
      source: twoBuilder.source,
      cashBufferPct,
      primaryStockAllocationPct,
      secondaryStockAllocationPct,
      targetCashAllocationPct,
      relativeStrengthLookbackDays: Number(
        twoBuilder.relativeStrengthLookbackDays,
      ),
      cashDefenseMovingAverageDays: Number(
        twoBuilder.cashDefenseMovingAverageDays,
      ),
      rebalanceDriftThresholdPct: Number(twoBuilder.rebalanceDriftThresholdPct),
      thesis: twoBuilder.thesis,
      cadence: twoBuilder.cadence,
      reviewDate: twoBuilder.reviewDate || null,
      targetUnit: twoBuilder.targetUnit,
      targetRangeMin: Number(twoBuilder.targetRangeMin),
      targetRangeMax: Number(twoBuilder.targetRangeMax),
      sentimentTriggers: twoBuilder.sentimentTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      conditionTriggers: twoBuilder.conditionTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      exitPlan: twoBuilder.exitPlan
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
    });
    setIsSavingDraft(false);
    setDraftSaved(saved);
    if (!saved)
      setBuilderError("Could not save the draft. Check the error above.");
  }

  return (
    <div className="stack">
      <div className="summary-grid research-summary">
        <Metric label="Strategies" value={String(strategies.length)} />
        <Metric
          label="Validated"
          value={`${validatedCount}/${strategies.length}`}
        />
        <Metric label="Investment confidence" value="Unavailable" />
        <Metric
          label="Backtests"
          value={`${completedBacktests}/${backtests.length || 0}`}
        />
      </div>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Research Priorities</h3>
            <p className="body-copy">
              Triage the selected strategy through validation, decision,
              backtest, and worker gates before promotion.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={`${researchPriorityReadyCount}/${researchPriorityItems.length} ready`}
              tone={
                researchPriorityReadyCount === researchPriorityItems.length
                  ? "good"
                  : "neutral"
              }
            />
            <StatusChip
              label={getReadinessSummaryLabel(researchPriorityItems)}
              tone={getReadinessSummaryTone(researchPriorityItems)}
            />
          </div>
        </div>
        <CompactReadinessGrid
          className="research-priority-grid"
          items={researchPriorityItems}
          onNavigate={onNavigate}
        />
        <div className="research-priority-footer">
          <span>
            {nextResearchPriorityItem
              ? `Next: ${nextResearchPriorityItem.label} - ${nextResearchPriorityItem.statusLabel}`
              : "All research priorities are clear for the selected strategy."}
          </span>
          {nextResearchPriorityItem && (
            <button
              onClick={() => openResearchPriorityItem(nextResearchPriorityItem)}
              type="button"
            >
              {nextResearchPriorityItem.actionLabel}
            </button>
          )}
        </div>
      </section>

      <section className="research-hero" aria-label="Research overview">
        <div className="research-hero-copy">
          <span>Research workspace</span>
          <strong>{selectedStrategy?.name}</strong>
          <p>
            Intake, validation, decision evidence, and backtest comparison now
            sit in one lifecycle view for {profile.displayName}.
          </p>
          <div className="status-stack">
            <StatusChip
              label={getStrategyValidationStatus(selectedStrategy)}
              tone={
                getStrategyValidationStatus(selectedStrategy) === "validated"
                  ? "good"
                  : "warn"
              }
            />
            <StatusChip label={formatSource(selectedStrategy.source)} />
          </div>
        </div>
        <div className="research-chart">
          <ConfidenceHistory
            accountId={selectedStrategy.platformAccountId}
            strategyId={selectedStrategy.strategyId}
            strategyVersionId={selectedStrategy.strategyVersionId}
            token={token}
            refreshKey={backtestHistoryRefreshKey(backtests)}
            compact
          />
        </div>
      </section>

      <TaskViewTabs
        activeId={activeResearchView}
        onChange={(view) =>
          setActiveResearchView(view as typeof activeResearchView)
        }
        tabs={[
          {
            id: "review",
            label: "Review",
            description: "Intake and selected strategy",
          },
          {
            id: "create",
            label: "Create",
            description: "Build a new version",
          },
          {
            id: "analyze",
            label: "Analyze",
            description: "Catalog, decision, and backtest",
            badge: `${comparisons.length}`,
          },
          {
            id: "jobs",
            label: "Jobs",
            description: "Progress and worker status",
            badge: `${jobs.length}`,
          },
        ]}
      />

      {activeResearchView === "review" && (
        <div className="two-column research-grid">
          <section className="surface">
            <div className="panel-heading">
              <h3>Strategy Intake</h3>
              <span className="step-indicator">AI + manual</span>
            </div>
            <div className="prompt-box">
              Create a manual strategy draft, then validate and backtest it.
            </div>
            <div className="data-list">
              <span>Account: {account?.name ?? "selected account"}</span>
              <span>Owner: {profile.displayName}</span>
              <span>Required: asset validation</span>
              <span>Required: deterministic backtest</span>
            </div>
            <div className="action-row">
              <button type="button" disabled>
                Generate proposal
              </button>
              <button
                type="button"
                onClick={() => setActiveResearchView("create")}
              >
                Create draft
              </button>
              <button
                className="secondary-action"
                onClick={() => onNavigate("strategy-builder")}
                type="button"
              >
                Open builder
              </button>
            </div>
            <p className="body-copy">
              Strategy proposal generation is not configured. Create a manual
              draft in the builder.
            </p>
          </section>

          <section className="surface">
            <div className="panel-heading">
              <h3>Selected Strategy</h3>
              <span className="step-indicator">{selectedStrategy.version}</span>
            </div>
            <label className="inline-field">
              <span>Strategy version</span>
              <select
                onChange={(event) =>
                  setSelectedStrategyVersionId(event.target.value)
                }
                value={selectedStrategy.strategyVersionId}
              >
                {strategies.map((strategy) => (
                  <option
                    key={strategy.strategyVersionId}
                    value={strategy.strategyVersionId}
                  >
                    {strategy.name} {strategy.version}
                  </option>
                ))}
              </select>
            </label>
            <dl className="definition-list">
              <div>
                <dt>Universe</dt>
                <dd>{selectedStrategy.universeSymbols.join(" + ")}</dd>
              </div>
              <div>
                <dt>Target allocation</dt>
                <dd>{getTargetAllocationLabel(selectedStrategy)}</dd>
              </div>
              <div>
                <dt>Asset validation</dt>
                <dd>{getAssetValidationLabel(selectedStrategy)}</dd>
              </div>
              <div>
                <dt>Rule stack</dt>
                <dd>
                  {getStrategyRuleDefinitions(selectedStrategy)
                    .map(([label, rule]) => `${label}: ${formatRule(rule)}`)
                    .join("; ")}
                </dd>
              </div>
            </dl>
            <div className="action-row">
              <button
                className="secondary-action"
                onClick={() => onNavigate("strategy-detail")}
                type="button"
              >
                View strategy detail
              </button>
              <button
                className="secondary-action"
                onClick={() => onNavigate("decision-workspace")}
                type="button"
              >
                Open decisions
              </button>
              <button
                className="secondary-action"
                onClick={() => onNavigate("confidence-center")}
                type="button"
              >
                View confidence
              </button>
            </div>
          </section>
        </div>
      )}

      {activeResearchView === "create" && (
        <section className="surface">
          <div className="panel-heading">
            <h3>Create Strategy Version</h3>
            <span className="step-indicator">Single or pair</span>
          </div>
          <div className="research-builder-grid">
            <div className="research-builder-panel">
              <h4>Single stock + cash</h4>
              <div className="form-grid research-form-grid">
                <label>
                  <span>Name</span>
                  <input
                    onChange={(event) =>
                      updateSingleBuilder("name", event.target.value)
                    }
                    value={singleBuilder.name}
                  />
                </label>
                <label>
                  <span>Symbol</span>
                  <input
                    onChange={(event) =>
                      updateSingleBuilder("symbol", event.target.value)
                    }
                    value={singleBuilder.symbol}
                  />
                </label>
                <label>
                  <span>Cash buffer</span>
                  <input
                    onChange={(event) =>
                      updateSingleBuilder("cashBufferPct", event.target.value)
                    }
                    type="number"
                    value={singleBuilder.cashBufferPct}
                  />
                </label>
                <label>
                  <span>Max stock</span>
                  <input
                    onChange={(event) =>
                      updateSingleBuilder(
                        "maxStockAllocationPct",
                        event.target.value,
                      )
                    }
                    type="number"
                    value={singleBuilder.maxStockAllocationPct}
                  />
                </label>
                <label>
                  <span>Entry MA</span>
                  <input
                    onChange={(event) =>
                      updateSingleBuilder(
                        "entryMovingAverageDays",
                        event.target.value,
                      )
                    }
                    type="number"
                    value={singleBuilder.entryMovingAverageDays}
                  />
                </label>
                <label>
                  <span>Exit MA</span>
                  <input
                    onChange={(event) =>
                      updateSingleBuilder(
                        "exitMovingAverageDays",
                        event.target.value,
                      )
                    }
                    type="number"
                    value={singleBuilder.exitMovingAverageDays}
                  />
                </label>
              </div>
              <button
                onClick={() => void submitSingleBuilder()}
                type="button"
                disabled={isSavingDraft}
              >
                {isSavingDraft ? "Saving draft…" : "Save single-stock draft"}
              </button>
            </div>
            <div className="research-builder-panel">
              <h4>Two stock rotation</h4>
              <div className="form-grid research-form-grid">
                <label>
                  <span>Name</span>
                  <input
                    onChange={(event) =>
                      updateTwoBuilder("name", event.target.value)
                    }
                    value={twoBuilder.name}
                  />
                </label>
                <label>
                  <span>Symbols</span>
                  <input
                    onChange={(event) => {
                      const [primarySymbol = "", secondarySymbol = ""] =
                        event.target.value.split(/[\s,+]+/);
                      updateTwoBuilder("primarySymbol", primarySymbol);
                      updateTwoBuilder("secondarySymbol", secondarySymbol);
                    }}
                    value={`${twoBuilder.primarySymbol} ${twoBuilder.secondarySymbol}`}
                  />
                </label>
                <label>
                  <span>Cash target</span>
                  <input
                    onChange={(event) =>
                      updateTwoBuilder(
                        "targetCashAllocationPct",
                        event.target.value,
                      )
                    }
                    type="number"
                    value={twoBuilder.targetCashAllocationPct}
                  />
                </label>
                <label>
                  <span>Primary target</span>
                  <input
                    onChange={(event) =>
                      updateTwoBuilder(
                        "primaryStockAllocationPct",
                        event.target.value,
                      )
                    }
                    type="number"
                    value={twoBuilder.primaryStockAllocationPct}
                  />
                </label>
                <label>
                  <span>Secondary target</span>
                  <input
                    onChange={(event) =>
                      updateTwoBuilder(
                        "secondaryStockAllocationPct",
                        event.target.value,
                      )
                    }
                    type="number"
                    value={twoBuilder.secondaryStockAllocationPct}
                  />
                </label>
                <label>
                  <span>Lookback</span>
                  <input
                    onChange={(event) =>
                      updateTwoBuilder(
                        "relativeStrengthLookbackDays",
                        event.target.value,
                      )
                    }
                    type="number"
                    value={twoBuilder.relativeStrengthLookbackDays}
                  />
                </label>
              </div>
              <button
                onClick={() => void submitTwoBuilder()}
                type="button"
                disabled={isSavingDraft}
              >
                {isSavingDraft ? "Saving draft…" : "Save two-stock draft"}
              </button>
            </div>
          </div>
          {builderError && <StatusChip label={builderError} tone="danger" />}
          {draftSaved && (
            <p role="status">
              Draft saved. Open the strategy registry to review and edit its
              policy.
            </p>
          )}
        </section>
      )}

      {activeResearchView === "analyze" && (
        <>
          <section className="surface">
            <div className="panel-heading">
              <h3>Strategy Catalog</h3>
              <span className="step-indicator">
                {strategies.length} versions
              </span>
            </div>
            <div className="table strategy-table">
              <div className="table-row table-head">
                <span>Strategy</span>
                <span>Universe</span>
                <span>Version</span>
                <span>Lifecycle</span>
                <span>Cash</span>
                <span>Investment confidence</span>
                <span>Validation</span>
              </div>
              {strategies.map((strategy) => (
                <button
                  className={
                    strategy.strategyVersionId ===
                    selectedStrategy.strategyVersionId
                      ? "table-row research-table-button is-active"
                      : "table-row research-table-button"
                  }
                  key={strategy.strategyVersionId}
                  onClick={() =>
                    setSelectedStrategyVersionId(strategy.strategyVersionId)
                  }
                  type="button"
                >
                  <span>{strategy.name}</span>
                  <span>{strategy.universeSymbols.join(" + ")}</span>
                  <span>{strategy.version}</span>
                  <span>{strategy.lifecycle}</span>
                  <span>{formatPercent(strategy.targetCashAllocationPct)}</span>
                  <span>Unavailable</span>
                  <span>
                    <StatusChip
                      label={getStrategyValidationStatus(strategy)}
                      tone={
                        getStrategyValidationStatus(strategy) === "validated"
                          ? "good"
                          : "warn"
                      }
                    />
                  </span>
                </button>
              ))}
            </div>
          </section>

          <div className="two-column research-grid">
            <section className="surface">
              <div className="panel-heading">
                <h3>Decision & Confidence</h3>
                <span className="step-indicator">
                  {selectedDecision?.action ?? "n/a"}
                </span>
              </div>
              <div className="summary-grid research-mini-metrics">
                <Metric
                  label="Action"
                  value={
                    selectedDecision ? (
                      <StatusChip
                        label={selectedDecision.action}
                        tone={getDecisionTone(selectedDecision.action)}
                      />
                    ) : (
                      "n/a"
                    )
                  }
                />
                <Metric
                  label="Drift"
                  value={
                    selectedDecision
                      ? formatPercent(selectedDecision.driftPct)
                      : "n/a"
                  }
                />
                <Metric
                  label="Data"
                  value={selectedDecision?.dataFreshnessStatus ?? "n/a"}
                />
                <Metric
                  label="Risk"
                  value={selectedDecision?.riskCheckStatus ?? "n/a"}
                />
              </div>
              {selectedDecision && (
                <>
                  <div className="table compact">
                    <div className="table-row table-head">
                      <span>Holding</span>
                      <span>Current</span>
                      <span>Target</span>
                      <span>Drift</span>
                    </div>
                    {selectedDecision.allocationDrift.map((allocation) => (
                      <div className="table-row" key={allocation.symbol}>
                        <span>{allocation.symbol}</span>
                        <span>
                          {formatPercent(allocation.currentAllocationPct)}
                        </span>
                        <span>
                          {formatPercent(allocation.targetAllocationPct)}
                        </span>
                        <span>{formatPercent(allocation.driftPct)}</span>
                      </div>
                    ))}
                  </div>
                  <div className="status-stack">
                    {selectedDecision.reasonCodes.map((reasonCode) => (
                      <StatusChip key={reasonCode} label={reasonCode} />
                    ))}
                  </div>
                </>
              )}
            </section>

            <section className="surface">
              <div className="panel-heading">
                <h3>Backtest & Comparison</h3>
                <span className="step-indicator">
                  {comparisons.length} ranked
                </span>
              </div>
              <div className="form-grid research-controls">
                <label>
                  <span>Sort</span>
                  <select
                    onChange={(event) =>
                      setSortBy(event.target.value as ComparisonSort)
                    }
                    value={sortBy}
                  >
                    <option value="totalReturnPct">Total return</option>
                    <option value="maxDrawdownPct">Max drawdown</option>
                    <option value="turnoverPct">Turnover</option>
                    <option value="timeInCashPct">Time in cash</option>
                  </select>
                </label>
                <label>
                  <span>Status</span>
                  <select
                    onChange={(event) =>
                      setStatusFilter(event.target.value as JobStatus | "all")
                    }
                    value={statusFilter}
                  >
                    <option value="completed">Completed</option>
                    <option value="running">Running</option>
                    <option value="all">All</option>
                  </select>
                </label>
              </div>
              <div className="table comparison-table">
                <div className="table-row table-head">
                  <span>Rank</span>
                  <span>Strategy</span>
                  <span>Return</span>
                  <span>Drawdown</span>
                  <span>Turnover</span>
                  <span>Cash</span>
                  <span>Investment confidence</span>
                  <span>Warning</span>
                </div>
                {comparisons.map((comparison) => (
                  <div className="table-row" key={comparison.backtest.id}>
                    <span>#{comparison.rank}</span>
                    <span>{comparison.backtest.strategyName}</span>
                    <span>{comparison.backtest.totalReturn}</span>
                    <span>{comparison.backtest.maxDrawdown}</span>
                    <span>{comparison.backtest.turnover}</span>
                    <span>{comparison.backtest.timeInCash}</span>
                    <span>Unavailable</span>
                    <span>{comparison.warnings[0]}</span>
                  </div>
                ))}
              </div>
              {selectedBacktest && (
                <div className="data-list">
                  <span>Run: {selectedBacktest.id}</span>
                  <span>Bars: {selectedBacktest.barCount}</span>
                  <span>Hash: {selectedBacktest.inputHash}</span>
                  <span>{selectedBacktest.decisionCounts}</span>
                </div>
              )}
              {selectedBacktest && (
                <div className="action-row">
                  <button
                    className="secondary-action"
                    onClick={() => onNavigate("backtest-detail")}
                    type="button"
                  >
                    View backtest detail
                  </button>
                  <button
                    className="secondary-action"
                    onClick={() => onNavigate("leaderboard")}
                    type="button"
                  >
                    Open leaderboard
                  </button>
                </div>
              )}
            </section>
          </div>
        </>
      )}

      {activeResearchView === "jobs" && (
        <JobProgressSection
          accountId={account?.id}
          backtests={backtests}
          isPollingProgress={isPollingProgress}
          jobs={jobs}
          progressLastUpdatedAt={progressLastUpdatedAt}
          progressPollError={progressPollError}
          token={token}
        />
      )}
    </div>
  );
}

// Strategy Builder Screen (moved from registry)
type BuilderReadinessItem = {
  id: string;
  label: string;
  description: string;
  status: WorkflowReadinessItem["status"];
  statusLabel: string;
};

function parseBuilderNumber(value: string) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function formatBuilderPercent(value: number | null) {
  return value === null ? "invalid" : `${value}%`;
}

function StrategyBuilderScreen({
  connectedAccount,
  onCreateSingleStockStrategy,
  onCreateTwoStockStrategy,
}: {
  connectedAccount?: ConnectedAccount;
  onCreateSingleStockStrategy: (input: SingleStockBuilderInput) => void;
  onCreateTwoStockStrategy: (input: TwoStockBuilderInput) => void;
}) {
  const [singleBuilder, setSingleBuilder] = useState({
    name: "AAPL vs Cash Momentum",
    symbol: "AAPL",
    source: "MANUAL" as Strategy["source"],
    cashBufferPct: "5",
    maxStockAllocationPct: "95",
    entryMovingAverageDays: "50",
    exitMovingAverageDays: "50",
    rebalanceDriftThresholdPct: "5",
    thesis: "Hold the core position while the trend remains intact.",
    cadence: "long_term" as const,
    reviewDate: "2026-12-31",
    targetUnit: "price" as const,
    targetRangeMin: "180",
    targetRangeMax: "220",
    sentimentTriggers: "thesis_invalidated",
    conditionTriggers: "price_below_exit_average",
    positionSizePct: "10",
    exitPlan: "price_below_moving_average",
  });
  const [twoBuilder, setTwoBuilder] = useState({
    name: "AAPL MSFT Relative Strength",
    primarySymbol: "AAPL",
    secondarySymbol: "MSFT",
    source: "MANUAL" as Strategy["source"],
    cashBufferPct: "5",
    primaryStockAllocationPct: "50",
    secondaryStockAllocationPct: "45",
    targetCashAllocationPct: "5",
    relativeStrengthLookbackDays: "63",
    cashDefenseMovingAverageDays: "100",
    rebalanceDriftThresholdPct: "5",
    thesis:
      "Rotate between the stronger stock while cash defense remains intact.",
    cadence: "weekly" as const,
    reviewDate: "2026-12-31",
    targetUnit: "price" as const,
    targetRangeMin: "180",
    targetRangeMax: "220",
    sentimentTriggers: "relative_strength_invalidated",
    conditionTriggers: "cash_defense_triggered",
    exitPlan: "cash_defense_price_below_moving_average",
  });
  const [singleBuilderError, setSingleBuilderError] = useState("");
  const [twoBuilderError, setTwoBuilderError] = useState("");
  const singleSymbol = singleBuilder.symbol.trim().toUpperCase();
  const singleCashBufferPct = parseBuilderNumber(singleBuilder.cashBufferPct);
  const singleMaxStockAllocationPct = parseBuilderNumber(
    singleBuilder.maxStockAllocationPct,
  );
  const singleEntryMovingAverageDays = parseBuilderNumber(
    singleBuilder.entryMovingAverageDays,
  );
  const singleExitMovingAverageDays = parseBuilderNumber(
    singleBuilder.exitMovingAverageDays,
  );
  const singleRebalanceDriftThresholdPct = parseBuilderNumber(
    singleBuilder.rebalanceDriftThresholdPct,
  );
  const singleSymbolIsValid =
    /^[A-Z]{1,5}$/.test(singleSymbol) && singleSymbol !== "CASH";
  const singleCashBufferIsValid =
    singleCashBufferPct !== null &&
    singleCashBufferPct >= 0 &&
    singleCashBufferPct <= 100;
  const singleMaxStockIsValid =
    singleMaxStockAllocationPct !== null &&
    singleMaxStockAllocationPct >= 0 &&
    singleMaxStockAllocationPct <= 100;
  const singleAllocationIsValid =
    singleCashBufferIsValid &&
    singleMaxStockIsValid &&
    singleMaxStockAllocationPct <= 100 - singleCashBufferPct;
  const singleTimingIsValid =
    singleEntryMovingAverageDays !== null &&
    singleEntryMovingAverageDays > 0 &&
    singleExitMovingAverageDays !== null &&
    singleExitMovingAverageDays > 0 &&
    singleRebalanceDriftThresholdPct !== null &&
    singleRebalanceDriftThresholdPct > 0;
  const singleReadinessItems: BuilderReadinessItem[] = [
    {
      id: "single-symbol",
      label: "Symbol",
      description: singleSymbolIsValid
        ? `${singleSymbol} is eligible for asset validation.`
        : "Use a 1-5 letter stock symbol other than CASH.",
      status: singleSymbolIsValid ? "complete" : "blocked",
      statusLabel: singleSymbolIsValid ? "valid" : "blocked",
    },
    {
      id: "single-allocation",
      label: "Allocation",
      description: singleAllocationIsValid
        ? `${formatBuilderPercent(singleMaxStockAllocationPct)} stock cap leaves ${formatBuilderPercent(singleCashBufferPct)} cash buffer.`
        : "Max stock allocation must fit inside the cash buffer limit.",
      status: singleAllocationIsValid ? "complete" : "blocked",
      statusLabel: singleAllocationIsValid ? "balanced" : "conflict",
    },
    {
      id: "single-timing",
      label: "Timing rules",
      description: singleTimingIsValid
        ? `${singleEntryMovingAverageDays}/${singleExitMovingAverageDays} day moving averages with ${formatBuilderPercent(singleRebalanceDriftThresholdPct)} rebalance drift.`
        : "Moving averages and rebalance drift must be positive numbers.",
      status: singleTimingIsValid ? "complete" : "blocked",
      statusLabel: singleTimingIsValid ? "ready" : "missing",
    },
  ];
  const singleBuilderIsReady = singleReadinessItems.every(
    (item) => item.status === "complete",
  );
  const primarySymbol = twoBuilder.primarySymbol.trim().toUpperCase();
  const secondarySymbol = twoBuilder.secondarySymbol.trim().toUpperCase();
  const twoCashBufferPct = parseBuilderNumber(twoBuilder.cashBufferPct);
  const primaryStockAllocationPct = parseBuilderNumber(
    twoBuilder.primaryStockAllocationPct,
  );
  const secondaryStockAllocationPct = parseBuilderNumber(
    twoBuilder.secondaryStockAllocationPct,
  );
  const targetCashAllocationPct = parseBuilderNumber(
    twoBuilder.targetCashAllocationPct,
  );
  const relativeStrengthLookbackDays = parseBuilderNumber(
    twoBuilder.relativeStrengthLookbackDays,
  );
  const cashDefenseMovingAverageDays = parseBuilderNumber(
    twoBuilder.cashDefenseMovingAverageDays,
  );
  const twoRebalanceDriftThresholdPct = parseBuilderNumber(
    twoBuilder.rebalanceDriftThresholdPct,
  );
  const primarySymbolIsValid = /^[A-Z]{1,5}$/.test(primarySymbol);
  const secondarySymbolIsValid = /^[A-Z]{1,5}$/.test(secondarySymbol);
  const twoSymbolsAreValid =
    primarySymbolIsValid &&
    secondarySymbolIsValid &&
    primarySymbol !== secondarySymbol;
  const twoAllocationTotal =
    (primaryStockAllocationPct ?? 0) +
    (secondaryStockAllocationPct ?? 0) +
    (targetCashAllocationPct ?? 0);
  const twoAllocationIsValid =
    primaryStockAllocationPct !== null &&
    primaryStockAllocationPct >= 0 &&
    secondaryStockAllocationPct !== null &&
    secondaryStockAllocationPct >= 0 &&
    targetCashAllocationPct !== null &&
    targetCashAllocationPct >= 0 &&
    Math.abs(twoAllocationTotal - 100) <= 0.01;
  const twoCashBufferIsValid =
    twoCashBufferPct !== null &&
    twoCashBufferPct >= 0 &&
    targetCashAllocationPct !== null &&
    targetCashAllocationPct >= twoCashBufferPct;
  const twoTimingIsValid =
    relativeStrengthLookbackDays !== null &&
    relativeStrengthLookbackDays > 0 &&
    cashDefenseMovingAverageDays !== null &&
    cashDefenseMovingAverageDays > 0 &&
    twoRebalanceDriftThresholdPct !== null &&
    twoRebalanceDriftThresholdPct > 0;
  const twoReadinessItems: BuilderReadinessItem[] = [
    {
      id: "two-symbols",
      label: "Symbols",
      description: twoSymbolsAreValid
        ? `${primarySymbol} and ${secondarySymbol} are distinct stock legs.`
        : "Use two distinct 1-5 letter stock symbols.",
      status: twoSymbolsAreValid ? "complete" : "blocked",
      statusLabel: twoSymbolsAreValid ? "valid" : "blocked",
    },
    {
      id: "two-allocation",
      label: "Allocation",
      description: twoAllocationIsValid
        ? `Targets total ${formatBuilderPercent(twoAllocationTotal)} across both stocks and cash.`
        : `Targets must total 100%; current total is ${formatBuilderPercent(twoAllocationTotal)}.`,
      status: twoAllocationIsValid ? "complete" : "blocked",
      statusLabel: twoAllocationIsValid ? "balanced" : "conflict",
    },
    {
      id: "two-cash",
      label: "Cash buffer",
      description: twoCashBufferIsValid
        ? `${formatBuilderPercent(targetCashAllocationPct)} cash target covers ${formatBuilderPercent(twoCashBufferPct)} buffer.`
        : "Cash target must be a positive value at or above the buffer.",
      status: twoCashBufferIsValid ? "complete" : "blocked",
      statusLabel: twoCashBufferIsValid ? "covered" : "blocked",
    },
    {
      id: "two-timing",
      label: "Timing rules",
      description: twoTimingIsValid
        ? `${relativeStrengthLookbackDays} day strength lookback with ${cashDefenseMovingAverageDays} day cash defense.`
        : "Lookback, cash defense, and rebalance drift must be positive numbers.",
      status: twoTimingIsValid ? "complete" : "blocked",
      statusLabel: twoTimingIsValid ? "ready" : "missing",
    },
  ];
  const twoBuilderIsReady = twoReadinessItems.every(
    (item) => item.status === "complete",
  );

  function updateSingleBuilder(key: keyof typeof singleBuilder, value: string) {
    setSingleBuilder((current) => ({ ...current, [key]: value }));
    setSingleBuilderError("");
  }

  function updateTwoBuilder(key: keyof typeof twoBuilder, value: string) {
    setTwoBuilder((current) => ({ ...current, [key]: value }));
    setTwoBuilderError("");
  }

  function submitSingleBuilder() {
    if (!singleSymbolIsValid) {
      setSingleBuilderError("Unsupported symbol");
      return;
    }
    if (
      !singleAllocationIsValid ||
      singleCashBufferPct === null ||
      singleMaxStockAllocationPct === null
    ) {
      setSingleBuilderError("Cash buffer conflict");
      return;
    }
    if (
      !singleTimingIsValid ||
      singleEntryMovingAverageDays === null ||
      singleExitMovingAverageDays === null ||
      singleRebalanceDriftThresholdPct === null
    ) {
      setSingleBuilderError("Timing rules incomplete");
      return;
    }

    onCreateSingleStockStrategy({
      name: singleBuilder.name,
      symbol: singleSymbol,
      source: singleBuilder.source,
      cashBufferPct: singleCashBufferPct,
      maxStockAllocationPct: singleMaxStockAllocationPct,
      entryMovingAverageDays: singleEntryMovingAverageDays,
      exitMovingAverageDays: singleExitMovingAverageDays,
      rebalanceDriftThresholdPct: singleRebalanceDriftThresholdPct,
      thesis: singleBuilder.thesis,
      cadence: singleBuilder.cadence,
      reviewDate: singleBuilder.reviewDate || null,
      targetUnit: singleBuilder.targetUnit,
      targetRangeMin: Number(singleBuilder.targetRangeMin),
      targetRangeMax: Number(singleBuilder.targetRangeMax),
      sentimentTriggers: singleBuilder.sentimentTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      conditionTriggers: singleBuilder.conditionTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      positionSizePct: Number(singleBuilder.positionSizePct),
      exitPlan: singleBuilder.exitPlan
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
    });
  }

  function submitTwoBuilder() {
    if (!primarySymbolIsValid || !secondarySymbolIsValid) {
      setTwoBuilderError("Unsupported symbol");
      return;
    }
    if (!twoSymbolsAreValid) {
      setTwoBuilderError("Use two distinct symbols");
      return;
    }
    if (
      !twoAllocationIsValid ||
      primaryStockAllocationPct === null ||
      secondaryStockAllocationPct === null ||
      targetCashAllocationPct === null
    ) {
      setTwoBuilderError("Targets must sum to 100%");
      return;
    }
    if (!twoCashBufferIsValid || twoCashBufferPct === null) {
      setTwoBuilderError("Cash target below buffer");
      return;
    }
    if (
      !twoTimingIsValid ||
      relativeStrengthLookbackDays === null ||
      cashDefenseMovingAverageDays === null ||
      twoRebalanceDriftThresholdPct === null
    ) {
      setTwoBuilderError("Timing rules incomplete");
      return;
    }

    onCreateTwoStockStrategy({
      name: twoBuilder.name,
      primarySymbol,
      secondarySymbol,
      source: twoBuilder.source,
      cashBufferPct: twoCashBufferPct,
      primaryStockAllocationPct,
      secondaryStockAllocationPct,
      targetCashAllocationPct,
      relativeStrengthLookbackDays,
      cashDefenseMovingAverageDays,
      rebalanceDriftThresholdPct: twoRebalanceDriftThresholdPct,
      thesis: twoBuilder.thesis,
      cadence: twoBuilder.cadence,
      reviewDate: twoBuilder.reviewDate || null,
      targetUnit: twoBuilder.targetUnit,
      targetRangeMin: Number(twoBuilder.targetRangeMin),
      targetRangeMax: Number(twoBuilder.targetRangeMax),
      sentimentTriggers: twoBuilder.sentimentTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      conditionTriggers: twoBuilder.conditionTriggers
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
      exitPlan: twoBuilder.exitPlan
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
    });
  }

  return (
    <div className="stack">
      <section className="surface">
        <h3>Single-Stock Strategy Builder</h3>
        <p className="body-copy">
          Create a strategy for one stock plus cash. Requires Alpaca asset
          validation before promotion.
        </p>
        <div className="form-grid strategy-builder-grid">
          <label>
            <span>Name</span>
            <input
              onChange={(e) => updateSingleBuilder("name", e.target.value)}
              value={singleBuilder.name}
            />
          </label>
          <label>
            <span>Stock symbol</span>
            <input
              onChange={(e) => updateSingleBuilder("symbol", e.target.value)}
              value={singleBuilder.symbol}
            />
          </label>
          <label>
            <span>Cash buffer %</span>
            <input
              type="number"
              onChange={(e) =>
                updateSingleBuilder("cashBufferPct", e.target.value)
              }
              value={singleBuilder.cashBufferPct}
            />
          </label>
          <label>
            <span>Max stock %</span>
            <input
              type="number"
              onChange={(e) =>
                updateSingleBuilder("maxStockAllocationPct", e.target.value)
              }
              value={singleBuilder.maxStockAllocationPct}
            />
          </label>
          <label>
            <span>Entry MA days</span>
            <input
              type="number"
              onChange={(e) =>
                updateSingleBuilder("entryMovingAverageDays", e.target.value)
              }
              value={singleBuilder.entryMovingAverageDays}
            />
          </label>
          <label>
            <span>Exit MA days</span>
            <input
              type="number"
              onChange={(e) =>
                updateSingleBuilder("exitMovingAverageDays", e.target.value)
              }
              value={singleBuilder.exitMovingAverageDays}
            />
          </label>
          <label>
            <span>Rebalance drift %</span>
            <input
              type="number"
              onChange={(e) =>
                updateSingleBuilder(
                  "rebalanceDriftThresholdPct",
                  e.target.value,
                )
              }
              value={singleBuilder.rebalanceDriftThresholdPct}
            />
          </label>
        </div>
        <div className="builder-readiness-panel">
          <div className="panel-heading">
            <div>
              <h4>Creation readiness</h4>
              <p className="body-copy">
                Resolve blocked checks before creating a strategy version.
              </p>
            </div>
            <StatusChip
              label={singleBuilderIsReady ? "Ready" : "Needs attention"}
              tone={singleBuilderIsReady ? "good" : "warn"}
            />
          </div>
          <CompactReadinessGrid
            className="builder-readiness-grid"
            items={singleReadinessItems}
          />
        </div>
        <div className="action-row">
          <button onClick={submitSingleBuilder} type="button">
            Create strategy version
          </button>
          {singleBuilderError && (
            <StatusChip label={singleBuilderError} tone="danger" />
          )}
        </div>
      </section>

      <section className="surface">
        <h3>Two-Stock Strategy Builder</h3>
        <p className="body-copy">
          Create a relative strength rotation strategy for two stocks plus cash.
        </p>
        <div className="form-grid strategy-builder-grid">
          <label>
            <span>Name</span>
            <input
              onChange={(e) => updateTwoBuilder("name", e.target.value)}
              value={twoBuilder.name}
            />
          </label>
          <label>
            <span>Primary symbol</span>
            <input
              onChange={(e) =>
                updateTwoBuilder("primarySymbol", e.target.value)
              }
              value={twoBuilder.primarySymbol}
            />
          </label>
          <label>
            <span>Secondary symbol</span>
            <input
              onChange={(e) =>
                updateTwoBuilder("secondarySymbol", e.target.value)
              }
              value={twoBuilder.secondarySymbol}
            />
          </label>
          <label>
            <span>Cash buffer %</span>
            <input
              type="number"
              onChange={(e) =>
                updateTwoBuilder("cashBufferPct", e.target.value)
              }
              value={twoBuilder.cashBufferPct}
            />
          </label>
          <label>
            <span>Primary target %</span>
            <input
              type="number"
              onChange={(e) =>
                updateTwoBuilder("primaryStockAllocationPct", e.target.value)
              }
              value={twoBuilder.primaryStockAllocationPct}
            />
          </label>
          <label>
            <span>Secondary target %</span>
            <input
              type="number"
              onChange={(e) =>
                updateTwoBuilder("secondaryStockAllocationPct", e.target.value)
              }
              value={twoBuilder.secondaryStockAllocationPct}
            />
          </label>
          <label>
            <span>Cash target %</span>
            <input
              type="number"
              onChange={(e) =>
                updateTwoBuilder("targetCashAllocationPct", e.target.value)
              }
              value={twoBuilder.targetCashAllocationPct}
            />
          </label>
        </div>
        <div className="builder-readiness-panel">
          <div className="panel-heading">
            <div>
              <h4>Creation readiness</h4>
              <p className="body-copy">
                Confirm each leg, target allocation, and timing rule before
                creating the version.
              </p>
            </div>
            <StatusChip
              label={twoBuilderIsReady ? "Ready" : "Needs attention"}
              tone={twoBuilderIsReady ? "good" : "warn"}
            />
          </div>
          <CompactReadinessGrid
            className="builder-readiness-grid"
            items={twoReadinessItems}
          />
        </div>
        <div className="action-row">
          <button onClick={submitTwoBuilder} type="button">
            Create two-stock version
          </button>
          {twoBuilderError && (
            <StatusChip label={twoBuilderError} tone="danger" />
          )}
        </div>
      </section>
    </div>
  );
}

// Strategy Detail Screen
function StrategyDetailScreen({
  strategy,
  connectedAccount,
  onNavigate,
}: {
  strategy?: Strategy;
  connectedAccount?: ConnectedAccount;
  onNavigate: (screen: ScreenId) => void;
}) {
  if (!strategy) {
    return <EmptyState label="Select a strategy to view details." />;
  }

  const decision = buildDecisionSummary(strategy, connectedAccount);
  const strategyValidationStatus = getStrategyValidationStatus(strategy);
  const detailReadinessItems: WorkflowReadinessItem[] = [
    {
      id: "validation",
      label: "Asset validation",
      description:
        strategyValidationStatus === "validated"
          ? `${strategy.name} has validated tradable assets.`
          : `${strategy.name} needs asset validation before promotion.`,
      status: strategyValidationStatus === "validated" ? "complete" : "blocked",
      statusLabel: strategyValidationStatus,
      targetScreen: "strategy-registry",
      actionLabel: "Open registry",
    },
    {
      id: "confidence",
      label: "Confidence signal",
      description:
        strategy.latestConfidence.score >= 70
          ? `${strategy.latestConfidence.label} confidence at ${strategy.latestConfidence.score}/100.`
          : `${strategy.latestConfidence.label} confidence needs review before execution.`,
      status: strategy.latestConfidence.score >= 70 ? "complete" : "pending",
      statusLabel: `${strategy.latestConfidence.score}/100`,
      targetScreen: "confidence-center",
      actionLabel: "Open confidence",
    },
    {
      id: "backtests",
      label: "Backtest evidence",
      description:
        strategy.backtests > 0
          ? `${strategy.backtests} deterministic backtest${strategy.backtests === 1 ? "" : "s"} attached.`
          : "Run deterministic backtest evidence before comparing this version.",
      status: strategy.backtests > 0 ? "complete" : "pending",
      statusLabel:
        strategy.backtests > 0 ? `${strategy.backtests} runs` : "missing",
      targetScreen: "backtest-lab",
      actionLabel: "Open backtests",
    },
    {
      id: "decision",
      label: "Decision preview",
      description: decision
        ? decision.orderIntentAllowed
          ? `${decision.action} decision can move toward preview.`
          : decision.riskCheckStatus === "blocked"
            ? decision.riskReasonCodes.join(", ")
            : `${decision.action} decision is waiting on order intent.`
        : "Decision details are available for supported strategies with a connected account.",
      status: decision?.orderIntentAllowed
        ? "complete"
        : decision?.riskCheckStatus === "blocked"
          ? "blocked"
          : "pending",
      statusLabel: decision?.orderIntentAllowed
        ? "eligible"
        : (decision?.riskCheckStatus ?? "not ready"),
      targetScreen: "decision-workspace",
      actionLabel: "Open decisions",
    },
    {
      id: "deployment",
      label: "Paper deployment",
      description:
        strategy.deployments > 0
          ? `${strategy.deployments} paper deployment${strategy.deployments === 1 ? "" : "s"} reference this version.`
          : "Promote through paper deployment before relying on live execution evidence.",
      status: strategy.deployments > 0 ? "complete" : "pending",
      statusLabel:
        strategy.deployments > 0 ? `${strategy.deployments} deployed` : "none",
      targetScreen: "paper-deployments",
      actionLabel: "Open deployments",
    },
  ];
  const detailReadyCount = detailReadinessItems.filter(
    (item) => item.status === "complete",
  ).length;
  const nextDetailReadinessItem = detailReadinessItems.find(
    (item) => item.status !== "complete",
  );

  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="Strategy" value={strategy.name} />
        <Metric label="Version" value={strategy.version} />
        <Metric label="Type" value={strategy.strategyType} />
        <Metric label="Lifecycle" value={strategy.lifecycle} />
      </div>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Strategy Detail Readiness</h3>
            <p className="body-copy">
              Confirm this version has validation, confidence, backtest,
              decision, and paper evidence before promotion.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={`${detailReadyCount}/${detailReadinessItems.length} ready`}
              tone={
                detailReadyCount === detailReadinessItems.length
                  ? "good"
                  : "neutral"
              }
            />
            <StatusChip
              label={getReadinessSummaryLabel(detailReadinessItems)}
              tone={getReadinessSummaryTone(detailReadinessItems)}
            />
          </div>
        </div>
        <CompactReadinessGrid
          className="strategy-detail-readiness-grid"
          items={detailReadinessItems}
          onNavigate={onNavigate}
        />
        <div className="strategy-detail-readiness-footer">
          <span>
            {nextDetailReadinessItem
              ? `Next: ${nextDetailReadinessItem.label} - ${nextDetailReadinessItem.statusLabel}`
              : "All strategy detail readiness checks are clear."}
          </span>
          {nextDetailReadinessItem && (
            <button
              onClick={() => onNavigate(nextDetailReadinessItem.targetScreen)}
              type="button"
            >
              {nextDetailReadinessItem.actionLabel}
            </button>
          )}
        </div>
      </section>

      <section className="surface">
        <h3>Version Definition</h3>
        <dl className="definition-list">
          <div>
            <dt>Source</dt>
            <dd>{formatSource(strategy.source)}</dd>
          </div>
          <div>
            <dt>Universe</dt>
            <dd>{strategy.universeSymbols.join(" + ")}</dd>
          </div>
          <div>
            <dt>Target allocation</dt>
            <dd>{getTargetAllocationLabel(strategy)}</dd>
          </div>
          <div>
            <dt>Asset validation</dt>
            <dd>{getAssetValidationLabel(strategy)}</dd>
          </div>
          {getStrategyRuleDefinitions(strategy).map(([label, rule]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{formatRule(rule)}</dd>
            </div>
          ))}
          <div>
            <dt>Risk rules</dt>
            <dd>{strategy.riskRules.join(", ")}</dd>
          </div>
        </dl>
      </section>

      <section className="surface">
        <h3>Latest Confidence</h3>
        <div className="summary-grid">
          <Metric
            label="Score"
            value={`${strategy.latestConfidence.score}/100`}
          />
          <Metric label="Label" value={strategy.latestConfidence.label} />
          <Metric label="Status" value={strategy.latestConfidence.status} />
          <Metric label="Source" value={strategy.latestConfidence.source} />
        </div>
        <dl className="definition-list">
          <div>
            <dt>Reason codes</dt>
            <dd className="status-stack">
              {strategy.latestConfidence.reasonCodes.map((code) => (
                <StatusChip key={code} label={code} />
              ))}
            </dd>
          </div>
          <div>
            <dt>Limitations</dt>
            <dd className="status-stack">
              {strategy.latestConfidence.limitations.map((lim) => (
                <StatusChip key={lim} label={lim} />
              ))}
            </dd>
          </div>
        </dl>
      </section>

      {decision && (
        <section className="surface">
          <h3>Current Decision</h3>
          <div className="summary-grid">
            <Metric
              label="Action"
              value={
                <StatusChip
                  label={decision.action}
                  tone={getDecisionTone(decision.action)}
                />
              }
            />
            <Metric label="Drift" value={formatPercent(decision.driftPct)} />
            <Metric
              label="Data freshness"
              value={decision.dataFreshnessStatus}
            />
            <Metric label="Risk gate" value={decision.riskCheckStatus} />
          </div>
        </section>
      )}
    </div>
  );
}

// Decision Run Workspace Screen
function DecisionWorkspaceScreen({
  strategies,
  connectedAccount,
}: {
  strategies: Strategy[];
  connectedAccount?: ConnectedAccount;
}) {
  const [selectedStrategyId, setSelectedStrategyId] = useState(
    strategies[0]?.strategyVersionId ?? "",
  );
  const selectedStrategy = strategies.find(
    (s) => s.strategyVersionId === selectedStrategyId,
  );
  const decision = selectedStrategy
    ? buildDecisionSummary(selectedStrategy, connectedAccount)
    : undefined;
  const previewReadinessItems = decision
    ? buildDecisionPreviewReadinessItems(decision)
    : [];
  const previewReadyCount = previewReadinessItems.filter(
    (item) => item.status === "complete",
  ).length;

  return (
    <div className="stack">
      <section className="surface">
        <h3>Run Configuration</h3>
        <div className="form-grid">
          <label>
            <span>Strategy version</span>
            <select
              value={selectedStrategyId}
              onChange={(e) => setSelectedStrategyId(e.target.value)}
            >
              {strategies.map((s) => (
                <option key={s.strategyVersionId} value={s.strategyVersionId}>
                  {s.name} {s.version}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span>Connected account</span>
            <input readOnly value={connectedAccount?.nickname ?? "None"} />
          </label>
          <label>
            <span>Data feed</span>
            <input readOnly value="Alpaca paper" />
          </label>
          <label>
            <span>Freshness tolerance</span>
            <input readOnly value="15 min" />
          </label>
        </div>
        <div className="action-row">
          <button type="button">Run decision</button>
          <button type="button">Refresh market data</button>
        </div>
      </section>

      {decision && (
        <>
          <section className="surface">
            <h3>Decision Result</h3>
            <div className="summary-grid">
              <Metric
                label="Action"
                value={
                  <StatusChip
                    label={decision.action}
                    tone={getDecisionTone(decision.action)}
                  />
                }
              />
              <Metric
                label="Stock drift"
                value={formatPercent(decision.driftPct)}
              />
              <Metric
                label="Data freshness"
                value={decision.dataFreshnessStatus}
              />
              <Metric label="Risk gate" value={decision.riskCheckStatus} />
            </div>
          </section>

          <section className="surface">
            <div className="panel-heading">
              <div>
                <h3>Preview Readiness</h3>
                <p className="body-copy">
                  Check the data, risk, confidence, and order intent gates
                  before generating a paper-order preview.
                </p>
              </div>
              <div className="status-stack">
                <StatusChip
                  label={`${previewReadyCount}/${previewReadinessItems.length} ready`}
                  tone={
                    previewReadyCount === previewReadinessItems.length
                      ? "good"
                      : "neutral"
                  }
                />
                <StatusChip
                  label={getReadinessSummaryLabel(previewReadinessItems)}
                  tone={getReadinessSummaryTone(previewReadinessItems)}
                />
              </div>
            </div>
            <CompactReadinessGrid
              className="decision-readiness-grid"
              items={previewReadinessItems}
            />
          </section>

          <section className="surface">
            <h3>Allocation Detail</h3>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Symbol</span>
                <span>Current</span>
                <span>Target</span>
                <span>Drift</span>
              </div>
              {decision.allocationDrift.map((a) => (
                <div className="table-row" key={a.symbol}>
                  <span>{a.symbol}</span>
                  <span>{formatPercent(a.currentAllocationPct)}</span>
                  <span>{formatPercent(a.targetAllocationPct)}</span>
                  <span>{formatPercent(a.driftPct)}</span>
                </div>
              ))}
            </div>
          </section>

          <section className="surface">
            <h3>Decision Evidence</h3>
            <dl className="definition-list">
              <div>
                <dt>Reason codes</dt>
                <dd className="status-stack">
                  {decision.reasonCodes.map((code) => (
                    <StatusChip key={code} label={code} />
                  ))}
                </dd>
              </div>
              <div>
                <dt>Confidence snapshot</dt>
                <dd>
                  {decision.confidenceSnapshot.label}{" "}
                  {decision.confidenceSnapshot.score}/100
                </dd>
              </div>
              <div>
                <dt>Order intent</dt>
                <dd>
                  {decision.orderIntentAllowed
                    ? "Eligible for preview"
                    : decision.strategyType ===
                        "two_stock_relative_strength_vs_cash"
                      ? "Multi-symbol preview not available yet"
                      : "Blocked - not generated"}
                </dd>
              </div>
            </dl>
            {decision.orderIntentAllowed && (
              <div className="action-row">
                <button type="button">Generate order preview</button>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}

// Decision Run Detail Screen
function DecisionDetailScreen({
  strategy,
  connectedAccount,
  onNavigate,
  strategies = [],
  token,
}: {
  strategy?: Strategy;
  connectedAccount?: ConnectedAccount;
  onNavigate: (screen: ScreenId) => void;
  strategies?: Strategy[];
  token?: string | null;
}) {
  const availableStrategies =
    strategies.length > 0 ? strategies : strategy ? [strategy] : [];
  const [selectedStrategyId, setSelectedStrategyId] = useState(
    strategy?.strategyVersionId ??
      availableStrategies[0]?.strategyVersionId ??
      "",
  );

  useEffect(() => {
    if (
      availableStrategies.length > 0 &&
      !availableStrategies.some(
        (candidate) => candidate.strategyVersionId === selectedStrategyId,
      )
    ) {
      setSelectedStrategyId(availableStrategies[0]?.strategyVersionId ?? "");
    }
  }, [availableStrategies, selectedStrategyId]);

  const activeStrategy =
    availableStrategies.find(
      (candidate) => candidate.strategyVersionId === selectedStrategyId,
    ) ?? availableStrategies[0];

  if (!activeStrategy) {
    return <EmptyState label="No decision run selected." />;
  }

  const decision = buildDecisionSummary(activeStrategy, connectedAccount);
  if (!decision) {
    return <EmptyState label="Unable to compute decision for this strategy." />;
  }

  const dataIsFresh = decision.dataFreshnessStatus === "fresh";
  const riskPassed = decision.riskCheckStatus === "passed";
  const confidenceStatus = decision.confidenceSnapshot.status;
  const confidenceIsReady =
    confidenceStatus === "validated" ||
    confidenceStatus === "backtested" ||
    confidenceStatus === "paper_observed";
  const confidenceIsBlocked =
    confidenceStatus === "degraded" || confidenceStatus === "expired";
  const actionableDecision =
    decision.action !== "HOLD_STOCK" && decision.action !== "HOLD_CASH";
  const decisionActionItems: WorkflowReadinessItem[] = [
    {
      id: "lineage",
      label: "Lineage evidence",
      description: `${decision.decisionId} links strategy and confidence evidence.`,
      status: "complete",
      statusLabel: "linked",
      targetScreen: "strategy-detail",
      actionLabel: "Open strategy",
    },
    {
      id: "freshness",
      label: "Data freshness",
      description: dataIsFresh
        ? "Portfolio data is fresh for this decision."
        : "Refresh portfolio data before using this decision for preview.",
      status: dataIsFresh ? "complete" : "blocked",
      statusLabel: dataIsFresh ? "fresh" : decision.dataFreshnessStatus,
      targetScreen: "portfolio-snapshots",
      actionLabel: "Open snapshots",
    },
    {
      id: "risk",
      label: "Risk gate",
      description: riskPassed
        ? "Risk checks passed for the current account snapshot."
        : decision.riskReasonCodes.join(", ") ||
          "Risk checks are blocking this decision.",
      status: riskPassed ? "complete" : "blocked",
      statusLabel: riskPassed ? "passed" : "blocked",
      targetScreen: "risk-guardrails",
      actionLabel: "Open guardrails",
    },
    {
      id: "confidence",
      label: "Confidence evidence",
      description: confidenceIsReady
        ? `${decision.confidenceSnapshot.label} confidence at ${decision.confidenceSnapshot.score}/100 is attached.`
        : "Confidence evidence needs review before preview generation.",
      status: confidenceIsReady
        ? "complete"
        : confidenceIsBlocked
          ? "blocked"
          : "pending",
      statusLabel: confidenceStatus,
      targetScreen: "confidence-center",
      actionLabel: "Open confidence",
    },
    {
      id: "intent",
      label: "Order intent",
      description: decision.orderIntentAllowed
        ? `${decision.action} action can generate an order preview.`
        : decision.strategyType === "two_stock_relative_strength_vs_cash"
          ? "Multi-symbol order preview is not available yet; review allocation drift before execution work."
          : actionableDecision
            ? `${decision.action} action is blocked until gates clear.`
            : `${decision.action} decision does not need a paper order preview.`,
      status: decision.orderIntentAllowed
        ? "complete"
        : actionableDecision
          ? "blocked"
          : "pending",
      statusLabel: decision.orderIntentAllowed
        ? "eligible"
        : decision.strategyType === "two_stock_relative_strength_vs_cash"
          ? "not supported"
          : actionableDecision
            ? "blocked"
            : "no trade",
      targetScreen: decision.orderIntentAllowed
        ? "order-preview"
        : "decision-workspace",
      actionLabel: decision.orderIntentAllowed
        ? "Open preview"
        : "Open workspace",
    },
  ];
  const decisionActionReadyCount = decisionActionItems.filter(
    (item) => item.status === "complete",
  ).length;
  const nextDecisionActionItem = decisionActionItems.find(
    (item) => item.status !== "complete",
  );

  return (
    <div className="stack">
      {availableStrategies.length > 1 && (
        <section className="surface">
          <label>
            <span>Decision strategy</span>
            <select
              value={activeStrategy.strategyVersionId}
              onChange={(event) => setSelectedStrategyId(event.target.value)}
            >
              {availableStrategies.map((candidate) => (
                <option
                  key={candidate.strategyVersionId}
                  value={candidate.strategyVersionId}
                >
                  {candidate.name} {candidate.version}
                </option>
              ))}
            </select>
          </label>
        </section>
      )}
      <div className="summary-grid">
        <Metric label="Decision ID" value={decision.decisionId} />
        <Metric
          label="Action"
          value={
            <StatusChip
              label={decision.action}
              tone={getDecisionTone(decision.action)}
            />
          }
        />
        <Metric label="Evaluated at" value={formatDate(decision.evaluatedAt)} />
        <Metric label="Risk gate" value={decision.riskCheckStatus} />
      </div>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Decision Action Summary</h3>
            <p className="body-copy">
              See whether lineage, data freshness, risk, confidence, and order
              intent are ready for preview.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={`${decisionActionReadyCount}/${decisionActionItems.length} ready`}
              tone={
                decisionActionReadyCount === decisionActionItems.length
                  ? "good"
                  : "neutral"
              }
            />
            <StatusChip
              label={getReadinessSummaryLabel(decisionActionItems)}
              tone={getReadinessSummaryTone(decisionActionItems)}
            />
          </div>
        </div>
        <CompactReadinessGrid
          className="decision-detail-action-grid"
          items={decisionActionItems}
          onNavigate={onNavigate}
        />
        <div className="decision-detail-action-footer">
          <span>
            {nextDecisionActionItem
              ? `Next: ${nextDecisionActionItem.label} - ${nextDecisionActionItem.statusLabel}`
              : "Decision is ready for order preview review."}
          </span>
          <button
            onClick={() =>
              onNavigate(
                nextDecisionActionItem?.targetScreen ?? "order-preview",
              )
            }
            type="button"
          >
            {nextDecisionActionItem?.actionLabel ?? "Open preview"}
          </button>
        </div>
      </section>

      <section className="surface">
        <h3>Allocation Snapshot</h3>
        <div className="table compact">
          <div className="table-row table-head">
            <span>Symbol</span>
            <span>Current</span>
            <span>Target</span>
            <span>Drift</span>
          </div>
          {decision.allocationDrift.map((a) => (
            <div className="table-row" key={a.symbol}>
              <span>{a.symbol}</span>
              <span>{formatPercent(a.currentAllocationPct)}</span>
              <span>{formatPercent(a.targetAllocationPct)}</span>
              <span>{formatPercent(a.driftPct)}</span>
            </div>
          ))}
        </div>
      </section>

      <StrategyPriceChart
        strategy={activeStrategy}
        decision={decision}
        token={token}
      />

      <section className="surface">
        <h3>Lineage</h3>
        <dl className="definition-list">
          <div>
            <dt>Strategy version</dt>
            <dd>{decision.strategyVersionId}</dd>
          </div>
          <div>
            <dt>Confidence snapshot</dt>
            <dd>
              {decision.confidenceSnapshot.confidenceId} -{" "}
              {decision.confidenceSnapshot.label}{" "}
              {decision.confidenceSnapshot.score}/100
            </dd>
          </div>
          <div>
            <dt>Reason codes</dt>
            <dd className="status-stack">
              {decision.reasonCodes.map((code) => (
                <StatusChip key={code} label={code} />
              ))}
            </dd>
          </div>
          {decision.riskReasonCodes.length > 0 && (
            <div>
              <dt>Risk reason codes</dt>
              <dd className="status-stack">
                {decision.riskReasonCodes.map((code) => (
                  <StatusChip key={code} label={code} tone="warn" />
                ))}
              </dd>
            </div>
          )}
        </dl>
      </section>
    </div>
  );
}

function StrategyPriceChart({
  strategy,
  decision,
  token,
}: {
  strategy: Strategy;
  decision: Decision;
  token?: string | null;
}) {
  const chartAllocations = useMemo(
    () =>
      decision.allocationDrift.filter(
        (allocation) => allocation.symbol !== "CASH",
      ),
    [decision.allocationDrift],
  );
  const chartSymbols = useMemo(
    () => chartAllocations.map((allocation) => allocation.symbol),
    [chartAllocations],
  );
  const [selectedChartSymbol, setSelectedChartSymbol] = useState(
    chartSymbols[0] ?? "",
  );
  const [selectedPriceHistoryPeriod, setSelectedPriceHistoryPeriod] =
    useState<PriceHistoryPeriod>("2Y");
  const [priceHistoryRequestAttempt, setPriceHistoryRequestAttempt] =
    useState(0);
  const activeChartSymbol = chartSymbols.includes(selectedChartSymbol)
    ? selectedChartSymbol
    : (chartSymbols[0] ?? "");
  const priceHistoryRange = useMemo(
    () =>
      decisionPriceHistoryRange(
        decision.evaluatedAt,
        selectedPriceHistoryPeriod,
      ),
    [decision.evaluatedAt, selectedPriceHistoryPeriod],
  );
  const [priceHistory, setPriceHistory] = useState<PriceHistory | null>(null);
  const [priceHistoryError, setPriceHistoryError] = useState<string | null>(
    null,
  );
  const [priceHistoryLoading, setPriceHistoryLoading] = useState(false);
  const chartData = useMemo(
    () =>
      priceHistory?.bars.map((bar) => ({
        time: bar.timestamp.slice(0, 10) as Time,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
      })) ?? [],
    [priceHistory],
  );
  const selectedAllocation = chartAllocations.find(
    (allocation) => allocation.symbol === activeChartSymbol,
  );
  const chartContextLabel = [
    `Symbol: ${activeChartSymbol || "Unavailable"}`,
    `Strategy: ${strategy.name} ${strategy.version}`,
  ].join(" · ");

  useEffect(() => {
    if (!chartSymbols.includes(selectedChartSymbol)) {
      setSelectedChartSymbol(chartSymbols[0] ?? "");
    }
  }, [chartSymbols, selectedChartSymbol]);

  useEffect(() => {
    if (!activeChartSymbol) {
      setPriceHistory(null);
      setPriceHistoryError(null);
      setPriceHistoryLoading(false);
      return;
    }
    if (!priceHistoryRange) {
      setPriceHistory(null);
      setPriceHistoryError("The decision date is unavailable.");
      setPriceHistoryLoading(false);
      return;
    }

    let cancelled = false;
    setPriceHistory(null);
    setPriceHistoryError(null);
    setPriceHistoryLoading(true);

    void stakesApi
      .priceHistory(
        strategy.platformAccountId,
        activeChartSymbol,
        priceHistoryRange.startDate,
        priceHistoryRange.endDate,
        token,
      )
      .then((history) => {
        if (!cancelled) setPriceHistory(history);
      })
      .catch((error) => {
        if (!cancelled) {
          if (error instanceof ApiRequestError) {
            setPriceHistoryError(
              error.code === "HTTP_ERROR"
                ? "The market data request failed (HTTP_ERROR)."
                : `${error.code}: ${error.message}`,
            );
          } else {
            setPriceHistoryError(
              error instanceof Error
                ? error.message
                : "Price history could not be loaded.",
            );
          }
        }
      })
      .finally(() => {
        if (!cancelled) setPriceHistoryLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [
    activeChartSymbol,
    priceHistoryRange,
    priceHistoryRequestAttempt,
    strategy.platformAccountId,
    token,
  ]);

  return (
    <section className="surface">
      <div className="panel-heading">
        <div>
          <h3>Price Chart</h3>
          <p className="body-copy">
            Daily price history before this decision.
          </p>
        </div>
        {priceHistoryError && priceHistoryRange && (
          <button
            disabled={priceHistoryLoading}
            onClick={() =>
              setPriceHistoryRequestAttempt((attempt) => attempt + 1)
            }
            type="button"
          >
            Retry price history
          </button>
        )}
      </div>
      <div className="chart-controls">
        <ChartSymbolSelector
          symbols={chartSymbols}
          selectedSymbol={activeChartSymbol}
          onSelect={setSelectedChartSymbol}
        />
        <PriceHistoryPeriodSelector
          period={selectedPriceHistoryPeriod}
          onSelect={setSelectedPriceHistoryPeriod}
        />
      </div>
      {selectedAllocation && (
        <div
          className="chart-allocation-context"
          role="group"
          aria-label="Selected allocation"
        >
          <span>Allocation</span>
          <strong>
            Current {formatPercent(selectedAllocation.currentAllocationPct)}
          </strong>
          <strong>
            Target {formatPercent(selectedAllocation.targetAllocationPct)}
          </strong>
          <strong>Drift {formatPercent(selectedAllocation.driftPct)}</strong>
        </div>
      )}
      <CandlestickChart
        data={chartData}
        height={220}
        loading={priceHistoryLoading}
        error={priceHistoryError ?? undefined}
        emptyMessage="No price history is available for this symbol."
        contextLabel={chartContextLabel}
      />
      <div
        className="chart-lineage-context"
        role="group"
        aria-label="Price chart lineage"
      >
        <span>Decision {decision.decisionId}</span>
        <span>Evaluated {formatDate(decision.evaluatedAt)}</span>
        {priceHistoryRange && (
          <span>
            Requested period {priceHistoryRange.startDate} through{" "}
            {priceHistoryRange.endDate}
          </span>
        )}
        <span>
          Price data{" "}
          {priceHistory?.dataStatus ??
            (priceHistoryLoading ? "loading" : "unavailable")}
        </span>
        {priceHistory && (
          <span>Request {priceHistory.requestMetadata.requestId}</span>
        )}
      </div>
      {priceHistory?.warnings.length ? (
        <p className="body-copy">
          Data note: {priceHistory.warnings.join(" · ")}
        </p>
      ) : null}
    </section>
  );
}

function TradeCallDashboardScreen({ tradeCalls }: { tradeCalls: TradeCall[] }) {
  const [selectedRunId, setSelectedRunId] = useState("");
  const sortedTradeCalls = useMemo(
    () =>
      [...tradeCalls].sort(
        (left, right) =>
          new Date(right.createdAt).getTime() -
          new Date(left.createdAt).getTime(),
      ),
    [tradeCalls],
  );

  useEffect(() => {
    if (
      sortedTradeCalls.length > 0 &&
      !sortedTradeCalls.some((tradeCall) => tradeCall.runId === selectedRunId)
    ) {
      setSelectedRunId(sortedTradeCalls[0]?.runId ?? "");
    }
  }, [selectedRunId, sortedTradeCalls]);

  const selectedCall =
    sortedTradeCalls.find((tradeCall) => tradeCall.runId === selectedRunId) ??
    sortedTradeCalls[0];
  const actionableCount = sortedTradeCalls.filter(
    (tradeCall) =>
      tradeCall.verification.status === "PASS" &&
      (tradeCall.finalCall === "BUY_CALL" ||
        tradeCall.finalCall === "SELL_CALL"),
  ).length;
  const blockedCount = sortedTradeCalls.filter(
    (tradeCall) =>
      tradeCall.verification.status === "FAIL" ||
      tradeCall.finalCall === "NO_TRADE" ||
      tradeCall.finalCall === "DATA_REJECTED",
  ).length;
  const promptableCount = sortedTradeCalls.filter((tradeCall) =>
    tradeCall.promptActions.some((action) => action.enabled),
  ).length;

  if (!selectedCall) {
    return (
      <div className="stack">
        <section className="surface">
          <h3>Trade Calls</h3>
          <EmptyState label="No trade calls are available for this account." />
        </section>
      </div>
    );
  }

  const promptAction = selectedCall.promptActions[0];
  const failedChecks = selectedCall.verification.failedItems;
  const sourceTraceComplete =
    selectedCall.sources.length > 0 &&
    selectedCall.verification.sourceTraceability === "PASS";
  const paperPromptEnabled = selectedCall.promptActions.some(
    (action) => action.enabled,
  );
  const blockedRoles = selectedCall.agentOutputs.filter(
    (record) => record.status === "blocked",
  );
  const missingRoleInputs = [
    ...new Set(
      selectedCall.agentOutputs.flatMap((record) => record.missingInputs),
    ),
  ];
  const callReadinessItems: CompactReadinessCardItem[] = [
    {
      id: "role-records",
      label: "Role records",
      description:
        blockedRoles.length > 0
          ? `Blocked: ${blockedRoles.map((record) => formatTradeCallLabel(record.role)).join(", ")}.`
          : missingRoleInputs.length > 0
            ? `Missing inputs: ${missingRoleInputs.join(", ")}.`
            : "Every role completed with all inputs.",
      status: blockedRoles.length > 0 ? "blocked" : "complete",
      statusLabel:
        blockedRoles.length > 0
          ? `${blockedRoles.length} blocked`
          : `${missingRoleInputs.length} missing`,
    },
    {
      id: "verification",
      label: "Verifier",
      description:
        selectedCall.verification.status === "PASS"
          ? `${selectedCall.verification.passesCompleted} verification passes completed.`
          : selectedCall.verification.blockedReasonCodes.join(", ") ||
            "Verification blocked this call.",
      status:
        selectedCall.verification.status === "PASS" ? "complete" : "blocked",
      statusLabel: selectedCall.verification.status,
    },
    {
      id: "failed-checks",
      label: "Failed checks",
      description:
        failedChecks.length === 0
          ? "No failed verification fields are attached to this call."
          : failedChecks
              .map((item) => `${item.field}: ${item.issue}`)
              .join(" | "),
      status: failedChecks.length === 0 ? "complete" : "blocked",
      statusLabel:
        failedChecks.length === 0 ? "clear" : `${failedChecks.length} failed`,
    },
    {
      id: "sources",
      label: "Source trace",
      description: sourceTraceComplete
        ? `${selectedCall.sources.length} source reference${selectedCall.sources.length === 1 ? "" : "s"} are linked.`
        : "Source trace is incomplete for this call.",
      status: sourceTraceComplete ? "complete" : "blocked",
      statusLabel: sourceTraceComplete
        ? `${selectedCall.sources.length} sources`
        : "incomplete",
    },
    {
      id: "prompt",
      label: "Prompt action",
      description: paperPromptEnabled
        ? "Supervised paper preview prompt is enabled for this verified call."
        : promptAction?.reasonCodes.join(", ") ||
          "No paper preview prompt is enabled for this call.",
      status: paperPromptEnabled ? "complete" : "blocked",
      statusLabel: paperPromptEnabled ? "enabled" : "blocked",
    },
  ];

  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="Calls" value={String(sortedTradeCalls.length)} />
        <Metric label="Actionable" value={String(actionableCount)} />
        <Metric label="Blocked" value={String(blockedCount)} />
        <Metric label="Promptable" value={String(promptableCount)} />
      </div>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Trade Call Review</h3>
            <p className="body-copy">
              Review verified calls, failed checks, source trace, and supervised
              paper-preview prompts.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={formatTradeCallLabel(selectedCall.finalCall)}
              tone={getTradeCallTone(selectedCall.finalCall)}
            />
            <StatusChip
              label={selectedCall.verification.status}
              tone={getVerificationTone(selectedCall.verification.status)}
            />
          </div>
        </div>
        <CompactReadinessGrid
          className="decision-readiness-grid"
          items={callReadinessItems}
        />
      </section>

      <section className="surface">
        <h3>Calls</h3>
        <div className="table">
          <div className="table-row table-head">
            <span>Ticker</span>
            <span>Call</span>
            <span>Verification</span>
            <span>Confidence</span>
            <span>Risk</span>
            <span>Prompt</span>
            <span>As of</span>
          </div>
          {sortedTradeCalls.map((tradeCall) => (
            <div className="table-row" key={tradeCall.runId}>
              <span>
                <button
                  className={
                    tradeCall.runId === selectedCall.runId
                      ? "research-table-button is-active"
                      : "research-table-button"
                  }
                  onClick={() => setSelectedRunId(tradeCall.runId)}
                  type="button"
                >
                  {tradeCall.ticker}
                </button>
              </span>
              <span>
                <StatusChip
                  label={formatTradeCallLabel(tradeCall.finalCall)}
                  tone={getTradeCallTone(tradeCall.finalCall)}
                />
              </span>
              <span>
                <StatusChip
                  label={tradeCall.verification.status}
                  tone={getVerificationTone(tradeCall.verification.status)}
                />
              </span>
              <span>
                <StatusChip
                  label={tradeCall.confidenceLabel ?? "unlabeled"}
                  tone={getTradeCallConfidenceTone(tradeCall.confidenceLabel)}
                />
              </span>
              <span>
                <StatusChip
                  label={tradeCall.riskLabel ?? "unlabeled"}
                  tone={getTradeCallRiskTone(tradeCall.riskLabel)}
                />
              </span>
              <span>
                {tradeCall.promptActions.some((action) => action.enabled)
                  ? "Enabled"
                  : "Blocked"}
              </span>
              <span>
                {formatDate(tradeCall.asOf)} {formatTime(tradeCall.asOf)}
              </span>
            </div>
          ))}
        </div>
      </section>

      <div className="two-column">
        <section className="surface">
          <h3>Call Detail</h3>
          <dl className="definition-list">
            <div>
              <dt>Run ID</dt>
              <dd>{selectedCall.runId}</dd>
            </div>
            <div>
              <dt>Direction</dt>
              <dd>{selectedCall.direction ?? "No position change"}</dd>
            </div>
            <div>
              <dt>Current price</dt>
              <dd>
                {selectedCall.currentPrice !== null
                  ? formatCurrency(selectedCall.currentPrice)
                  : "No price"}
              </dd>
            </div>
            <div>
              <dt>Entry zone</dt>
              <dd>
                {selectedCall.entryZone
                  ? `${formatCurrency(selectedCall.entryZone.low)} - ${formatCurrency(
                      selectedCall.entryZone.high,
                    )}`
                  : "No actionable entry"}
              </dd>
            </div>
            <div>
              <dt>Stop loss</dt>
              <dd>
                {selectedCall.stopLoss
                  ? `${formatCurrency(selectedCall.stopLoss.price)} - ${selectedCall.stopLoss.basis}`
                  : "No stop generated"}
              </dd>
            </div>
            <div>
              <dt>Risk reward</dt>
              <dd>{formatTradeCallRiskReward(selectedCall.riskReward)}</dd>
            </div>
          </dl>
        </section>

        <section className="surface">
          <h3>Verifier Notes</h3>
          <dl className="definition-list">
            <div>
              <dt>Labels</dt>
              <dd className="status-stack">
                <StatusChip
                  label={`Confidence ${selectedCall.confidenceLabel ?? "unlabeled"}`}
                  tone={getTradeCallConfidenceTone(
                    selectedCall.confidenceLabel,
                  )}
                />
                <StatusChip
                  label={`Risk ${selectedCall.riskLabel ?? "unlabeled"}`}
                  tone={getTradeCallRiskTone(selectedCall.riskLabel)}
                />
              </dd>
            </div>
            <div>
              <dt>Blocked reason codes</dt>
              <dd className="status-stack">
                {selectedCall.verification.blockedReasonCodes.length > 0 ? (
                  selectedCall.verification.blockedReasonCodes.map((code) => (
                    <StatusChip key={code} label={code} tone="warn" />
                  ))
                ) : (
                  <StatusChip label="None" tone="good" />
                )}
              </dd>
            </div>
            <div>
              <dt>Trade thesis</dt>
              <dd>{selectedCall.tradeThesis.join(" ") || "No thesis"}</dd>
            </div>
            <div>
              <dt>Contrary thesis</dt>
              <dd>
                {selectedCall.contraryThesis.join(" ") || "No contrary thesis"}
              </dd>
            </div>
          </dl>
        </section>
      </div>

      <section className="surface">
        <h3>Ranking Columns</h3>
        {selectedCall.rankingColumns ? (
          <dl className="definition-list">
            <div>
              <dt>Setup type</dt>
              <dd>{selectedCall.rankingColumns.setupType ?? "None"}</dd>
            </div>
            <div>
              <dt>Relative strength percentile (60 sessions)</dt>
              <dd>
                {formatTradeCallOptionalNumber(
                  selectedCall.rankingColumns.relativeStrengthPercentile,
                )}
              </dd>
            </div>
            <div>
              <dt>Reward/risk to T1</dt>
              <dd>
                {formatRewardRiskMultiple(
                  selectedCall.rankingColumns.rewardRiskT1,
                ) ?? "Unavailable"}
              </dd>
            </div>
            <div>
              <dt>ATR percent</dt>
              <dd>
                {formatTradeCallOptionalNumber(
                  selectedCall.rankingColumns.atrPct,
                  "%",
                )}
              </dd>
            </div>
            <div>
              <dt>Dollar volume (20 sessions)</dt>
              <dd>
                {formatNullableCurrency(
                  selectedCall.rankingColumns.dollarVolume,
                )}
              </dd>
            </div>
            <div>
              <dt>Distance to invalidation</dt>
              <dd>
                {formatTradeCallOptionalNumber(
                  selectedCall.rankingColumns.distanceToInvalidationPct,
                  "%",
                )}
                {selectedCall.rankingColumns.distanceToInvalidationBasis
                  ? ` (to ${
                      selectedCall.rankingColumns
                        .distanceToInvalidationBasis === "plan_invalidation"
                        ? "plan invalidation"
                        : "swing low"
                    })`
                  : ""}
              </dd>
            </div>
            <div>
              <dt>Event flag</dt>
              <dd>
                {selectedCall.rankingColumns.eventFlag === null
                  ? "Not checked"
                  : selectedCall.rankingColumns.eventFlag
                    ? "Event inside horizon"
                    : "No event"}
              </dd>
            </div>
            <div>
              <dt>Risk cohort</dt>
              <dd>
                {selectedCall.rankingColumns.cohortSize} rows
                {selectedCall.rankingColumns.cohortFingerprint
                  ? ` (fingerprint ${selectedCall.rankingColumns.cohortFingerprint.slice(0, 12)})`
                  : ""}
              </dd>
            </div>
          </dl>
        ) : (
          <EmptyState label="This call was stored before ranking columns existed." />
        )}
      </section>

      <section className="surface">
        <h3>Targets</h3>
        {selectedCall.targets.length === 0 ? (
          <EmptyState label="No targets were generated for this call." />
        ) : (
          <div className="table compact">
            <div className="table-row table-head">
              <span>Label</span>
              <span>Price</span>
              <span>Gain</span>
              <span>Basis</span>
            </div>
            {selectedCall.targets.map((target) => (
              <div className="table-row" key={target.label}>
                <span>{target.label}</span>
                <span>{formatCurrency(target.price)}</span>
                <span>{formatPercent(target.expectedGainPct)}</span>
                <span>{target.basis}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="surface">
        <h3>Source Trace</h3>
        <div className="table compact">
          <div className="table-row table-head">
            <span>Field</span>
            <span>Source</span>
            <span>Timestamp</span>
            <span>Reference</span>
          </div>
          {selectedCall.sources.map((source) => (
            <div
              className="table-row"
              key={`${source.field}-${source.urlOrFeedId}`}
            >
              <span>{source.field}</span>
              <span>{source.source}</span>
              <span>
                {formatDate(source.timestamp)} {formatTime(source.timestamp)}
              </span>
              <span>{source.urlOrFeedId}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="surface">
        <h3>Role Records</h3>
        <div className="table">
          <div className="table-row table-head">
            <span>Role and summary</span>
            <span>Status</span>
            <span>Confidence</span>
            <span>Data as of</span>
            <span>Missing inputs</span>
            <span>Reason codes</span>
          </div>
          {selectedCall.agentOutputs.map((record) => (
            <div className="table-row" key={record.role}>
              <span>
                <strong>{formatTradeCallLabel(record.role)}</strong>{" "}
                {[record.summary, ...record.openQuestions].join(" ")}
              </span>
              <span>
                <StatusChip
                  label={record.status}
                  tone={getTradeCallRoleTone(record.status)}
                />
              </span>
              <span>
                <StatusChip
                  label={record.confidence}
                  tone={getTradeCallConfidenceTone(record.confidence)}
                />
              </span>
              <span>
                {Object.entries(record.dataAsOf)
                  .map(
                    ([source, asOf]) =>
                      `${formatTradeCallSourceName(source)} ${formatDate(asOf)} ${formatTime(asOf)}`,
                  )
                  .join("; ") || "No sources read"}
              </span>
              <span>{record.missingInputs.join(", ") || "None"}</span>
              <span>{record.reasonCodes.join(", ") || "None"}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="surface">
        <h3>Prompt Actions</h3>
        <div className="table compact">
          <div className="table-row table-head">
            <span>Action</span>
            <span>State</span>
            <span>Label</span>
            <span>Reason codes</span>
          </div>
          {selectedCall.promptActions.map((action) => (
            <div className="table-row" key={action.action}>
              <span>{formatTradeCallLabel(action.action)}</span>
              <span>
                <StatusChip
                  label={action.enabled ? "enabled" : "blocked"}
                  tone={action.enabled ? "good" : "warn"}
                />
              </span>
              <span>{action.label}</span>
              <span>{action.reasonCodes.join(", ") || "None"}</span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

// Confidence Center Screen
function ConfidenceCenterScreen({
  backtests,
  strategy,
  token,
}: {
  backtests: Backtest[];
  strategy?: Strategy;
  token?: string | null;
}) {
  if (!strategy) {
    return <EmptyState label="Select a strategy to view confidence." />;
  }

  return (
    <section className="surface">
      <h3>Confidence History</h3>
      <ConfidenceHistory
        accountId={strategy.platformAccountId}
        strategyId={strategy.strategyId}
        strategyVersionId={strategy.strategyVersionId}
        token={token}
        refreshKey={backtestHistoryRefreshKey(backtests)}
      />
    </section>
  );
}

const chartTime = (timestamp: string) => timestamp.slice(0, 10) as Time;
const marketDataTime = (timestamp: string, timeframe: "1Day" | "1Hour") =>
  timeframe === "1Hour"
    ? (Math.floor(new Date(timestamp).getTime() / 1000) as Time)
    : chartTime(timestamp);
const formatMarketDataPrice = (value: number) => `$${value}`;

// Backtest Detail Screen
function BacktestDetailScreen({
  backtest,
  onNavigate,
  token,
}: {
  backtest?: Backtest;
  onNavigate: (screen: ScreenId) => void;
  token?: string | null;
}) {
  const [loadedTrades, setTrades] = useState<BacktestTrade[]>([]);
  const [loadedEquityCurve, setEquityCurve] = useState<BacktestEquityCurvePoint[]>(
    [],
  );
  const [selectedMarketDataSymbol, setSelectedMarketDataSymbol] = useState("");
  const [isLoadingDetail, setIsLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState("");

  useEffect(() => {
    if (!backtest) {
      setTrades([]);
      setEquityCurve([]);
      setDetailError("");
      return;
    }

    let isCancelled = false;
    setIsLoadingDetail(true);
    setDetailError("");

    Promise.all([
      stakesApi.backtestTrades(backtest.platformAccountId, backtest.id, token),
      stakesApi.backtestEquityCurve(
        backtest.platformAccountId,
        backtest.id,
        token,
      ),
    ])
      .then(([nextTrades, nextEquityCurve]) => {
        if (isCancelled) {
          return;
        }
        setTrades(nextTrades);
        setEquityCurve(nextEquityCurve);
      })
      .catch((error) => {
        if (isCancelled) {
          return;
        }
        setTrades([]);
        setEquityCurve([]);
        setDetailError(
          error instanceof Error
            ? error.message
            : "Unable to load backtest detail.",
        );
      })
      .finally(() => {
        if (!isCancelled) {
          setIsLoadingDetail(false);
        }
      });

    return () => {
      isCancelled = true;
    };
    // Progress polling recreates backtest objects every tick; refetch detail
    // only when the selected backtest or its status changes.
  }, [backtest?.platformAccountId, backtest?.id, backtest?.status, token]);

  const trades = loadedTrades[0]?.backtestId === backtest?.id ? loadedTrades : [];
  const equityCurve =
    loadedEquityCurve[0]?.backtestId === backtest?.id ? loadedEquityCurve : [];
  const equityChartData = equityCurve.map((point) => ({
    time: chartTime(point.timestamp),
    value: point.equity,
  }));
  const drawdownChartData = equityCurve.map((point) => ({
    time: chartTime(point.timestamp),
    value: point.drawdownPct,
  }));
  const cashExposureChartData = equityCurve.map((point) => ({
    time: chartTime(point.timestamp),
    value: point.cashAllocationPct,
  }));
  const marketDataSnapshot = backtest?.marketDataSnapshot ?? null;
  const marketDataSeries = marketDataSnapshot?.series ?? [];
  const strategySymbol = marketDataSeries[0]?.symbol;
  const selectedMarketDataSeries =
    marketDataSeries.find(
      (series) => series.symbol === selectedMarketDataSymbol,
    ) ?? marketDataSeries[0];
  const marketDataChart = useMemo(() => {
    const symbol = selectedMarketDataSeries?.symbol;
    const bars = selectedMarketDataSeries?.bars ?? [];
    const timeframe = marketDataSnapshot?.timeframe ?? "1Day";
    const closeData = bars.map((bar) => ({
      time: marketDataTime(bar.timestamp, timeframe),
      value: bar.close,
    }));
    const completeCandleCount = bars.filter(
      (bar) => bar.open !== null && bar.high !== null && bar.low !== null,
    ).length;
    const closeSeries = {
      name: `${symbol ?? "Price"} close`,
      data: closeData,
      color: getThemeColor("--theme-chart-price", "#308902"),
      showPoints: true,
    };
    const chart = {
      series: [closeSeries],
      closePointCount: closeData.length,
      completeCandleCount,
    };

    if (bars.length === 0 || symbol !== strategySymbol) {
      return {
        ...chart,
        markers: [],
        patternDescription: "",
      };
    }

    const markers = loadedTrades
      .filter(
        (trade) => trade.backtestId === backtest?.id && trade.symbol === symbol,
      )
      .map((trade) => {
        const isBuy = trade.side === "buy";
        return {
          time: marketDataTime(trade.executedAt, timeframe),
          position: isBuy ? ("belowBar" as const) : ("aboveBar" as const),
          shape: isBuy ? ("arrowUp" as const) : ("arrowDown" as const),
          color: isBuy
            ? getThemeColor("--theme-chart-entry-signal", "#308902")
            : getThemeColor("--theme-chart-exit-signal", "#e40014"),
          text: trade.side.toUpperCase(),
        };
      });
    const windows = backtestMovingAverageWindows(backtest?.strategyDefinition);
    if (!windows) {
      return {
        ...chart,
        markers,
        patternDescription: "This run has no saved moving-average definition.",
      };
    }

    const { entryDays, exitDays } = windows;
    const closes = bars.map((bar) => bar.close);
    const movingAverageAt = (index: number, days: number) => {
      const windowStart = Math.max(0, index - Math.max(days, 1) + 1);
      const window = closes.slice(windowStart, index + 1);
      return window.reduce((sum, close) => sum + close, 0) / window.length;
    };
    const entryLimits = bars.map((_, index) => ({
      time: closeData[index].time,
      value: movingAverageAt(index, entryDays),
    }));
    const exitLimits = bars.map((_, index) => ({
      time: closeData[index].time,
      value: movingAverageAt(index, exitDays),
    }));
    const movingAverageLabel = (days: number) => `${days}-bar average`;
    const entryLimitName = `Entry limit (${movingAverageLabel(entryDays)})`;
    const exitLimitName = `Exit limit (${movingAverageLabel(exitDays)})`;
    const sameLimit = entryDays === exitDays;
    const series = [
      closeSeries,
      {
        name: sameLimit
          ? `Entry / exit limit (${movingAverageLabel(entryDays)})`
          : entryLimitName,
        data: entryLimits,
        color: getThemeColor("--theme-chart-entry-limit", "#5e534a"),
        lineWidth: 1 as const,
      },
      ...(sameLimit
        ? []
        : [
            {
              name: exitLimitName,
              data: exitLimits,
              color: getThemeColor("--theme-chart-exit-limit", "#8a5a00"),
              lineWidth: 1 as const,
            },
          ]),
    ];
    return {
      ...chart,
      series,
      markers,
      patternDescription: `Entry when close reaches or exceeds its ${entryDays}-bar average; exit when close falls below its ${exitDays}-bar average.`,
    };
  }, [
    backtest?.id,
    backtest?.strategyDefinition,
    marketDataSnapshot?.timeframe,
    loadedTrades,
    selectedMarketDataSeries,
    strategySymbol,
  ]);

  if (!backtest) {
    return <EmptyState label="Select a backtest to view details." />;
  }

  const backtestIsCompleted = backtest.status === "completed";
  const backtestIsTerminalBlocked =
    backtest.status === "failed" || backtest.status === "cancelled";
  const detailDataLoaded = trades.length > 0 && equityCurve.length > 0;
  const providerEvidenceLinked =
    Boolean(backtest.inputHash) &&
    Boolean(backtest.requestId) &&
    Boolean(backtest.marketDataContentHash) &&
    backtest.barCount > 0;
  const missingDataClear = backtest.missingDataFlags.length === 0;
  const hasMaterialWarning =
    backtest.warning.trim().length > 0 &&
    !/within guardrail|none|no warning/i.test(backtest.warning);
  const backtestHealthItems: WorkflowReadinessItem[] = [
    {
      id: "run-status",
      label: "Run status",
      description: backtestIsCompleted
        ? `${backtest.id} completed and is available for review.`
        : backtestIsTerminalBlocked
          ? `${backtest.id} ended as ${backtest.status}.`
          : `${backtest.id} is still ${backtest.status}.`,
      status: backtestIsCompleted
        ? "complete"
        : backtest.status === "failed"
          ? "error"
          : backtestIsTerminalBlocked
            ? "blocked"
            : "pending",
      statusLabel: backtest.status,
      targetScreen: "backtest-lab",
      actionLabel: "Open lab",
    },
    {
      id: "detail-data",
      label: "Detail data",
      description: detailError
        ? detailError
        : detailDataLoaded
          ? `${trades.length} trades and ${equityCurve.length} equity points loaded.`
          : isLoadingDetail
            ? "Trade ledger and equity curve are loading from the API."
            : "Trade ledger and equity curve are not loaded yet.",
      status: detailError
        ? "error"
        : detailDataLoaded
          ? "complete"
          : "pending",
      statusLabel: detailError
        ? "error"
        : detailDataLoaded
          ? "loaded"
          : isLoadingDetail
            ? "loading"
            : "pending",
      targetScreen: "backtest-detail",
      actionLabel: "Review detail",
    },
    {
      id: "provider-evidence",
      label: "Provider evidence",
      description: providerEvidenceLinked
        ? "Request ID, input hash, market-data snapshot hash, and bar count are available for audit."
        : "Provider request ID, input hash, market-data snapshot hash, or bar count is missing.",
      status: providerEvidenceLinked ? "complete" : "blocked",
      statusLabel: providerEvidenceLinked ? "linked" : "missing",
      targetScreen: "provider-requests",
      actionLabel: "Open evidence",
    },
    {
      id: "data-quality",
      label: "Data quality",
      description: missingDataClear
        ? "No missing-data flags are attached to this run."
        : backtest.missingDataFlags.join(", "),
      status: missingDataClear ? "complete" : "pending",
      statusLabel: missingDataClear
        ? "clear"
        : `${backtest.missingDataFlags.length} flagged`,
      targetScreen: "backtest-lab",
      actionLabel: "Open lab",
    },
    {
      id: "result-warning",
      label: "Result warning",
      description: hasMaterialWarning
        ? backtest.warning
        : "No material performance warning is blocking comparison review.",
      status: hasMaterialWarning ? "pending" : "complete",
      statusLabel: hasMaterialWarning ? "review" : "clear",
      targetScreen: "leaderboard",
      actionLabel: "Open leaderboard",
    },
  ];
  const backtestHealthReadyCount = backtestHealthItems.filter(
    (item) => item.status === "complete",
  ).length;
  const backtestHealthBlockerCount = backtestHealthItems.filter(
    (item) => item.status === "blocked" || item.status === "error",
  ).length;
  const backtestHealthErrorCount = backtestHealthItems.filter(
    (item) => item.status === "error",
  ).length;
  const nextBacktestHealthItem = backtestHealthItems.find(
    (item) => item.status !== "complete",
  );

  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="Backtest ID" value={backtest.id} />
        <Metric label="Status" value={backtest.status} />
        <Metric
          label="Date range"
          value={`${formatDate(backtest.startDate)} - ${formatDate(backtest.endDate)}`}
        />
        <Metric label="Total return" value={backtest.totalReturn} />
        <Metric label="Benchmark delta" value={backtest.benchmarkDelta} />
        <Metric label="Sharpe" value={backtest.sharpe} />
      </div>

      <section id="backtest-stock-chart" className="surface">
        <div className="panel-heading">
          <div>
            <h3>Underlying Stock Prices</h3>
            <p className="body-copy">
              {marketDataSnapshot && selectedMarketDataSeries
                ? `${selectedMarketDataSeries.symbol} price points from the market-data snapshot captured for this run.`
                : "No price data was saved with this run. Start a new backtest to fetch and chart historical prices."}
            </p>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("backtest-lab")}
          >
            {marketDataSnapshot ? "Back to backtests" : "Start a new run"}
          </button>
        </div>
        {marketDataSnapshot && (
          <div className="chart-controls">
            <ChartSymbolSelector
              symbols={marketDataSeries.map((series) => series.symbol)}
              selectedSymbol={selectedMarketDataSeries?.symbol ?? ""}
              onSelect={setSelectedMarketDataSymbol}
            />
          </div>
        )}
        <MultiLineChart
          series={marketDataChart.series}
          markers={marketDataChart.markers}
          height={260}
          emptyMessage={
            marketDataSnapshot
              ? "No close points are available for this symbol."
              : "No captured market-data snapshot is available for this run."
          }
          contextLabel={
            marketDataSnapshot && selectedMarketDataSeries
              ? `${selectedMarketDataSeries.symbol} ${marketDataSnapshot.timeframe} prices from ${marketDataSnapshot.startDate} through ${marketDataSnapshot.endDate}`
              : "Captured stock prices for this backtest"
          }
        />
        {marketDataChart.patternDescription && (
          <p className="body-copy">{marketDataChart.patternDescription}</p>
        )}
        {marketDataSnapshot && selectedMarketDataSeries && (
          <>
            <div
              className="chart-lineage-context"
              role="group"
              aria-label="Backtest market data source"
            >
              <span>
                Snapshot period {marketDataSnapshot.startDate} through{" "}
                {marketDataSnapshot.endDate}
              </span>
              <span>
                {marketDataSnapshot.timeframe} · {marketDataSnapshot.adjustment} adjusted
              </span>
              <span>
                ALPACA {marketDataSnapshot.providerEnvironment} · captured{" "}
                {new Date(marketDataSnapshot.capturedAt).toLocaleString()}
              </span>
              <span>
                {marketDataChart.closePointCount} close points shown ·{" "}
                {marketDataChart.completeCandleCount} complete OHLC bars
              </span>
              <span>Snapshot {marketDataSnapshot.snapshotId}</span>
            </div>
            {marketDataChart.closePointCount < selectedMarketDataSeries.bars.length && (
              <p className="body-copy">
                Some snapshot rows have no close value and are omitted from the
                chart; all raw rows remain available below.
              </p>
            )}
            {selectedMarketDataSeries.requestMetadata.source ===
              "static_fixture" && (
                <p className="body-copy" role="note">
                  Local fixture data contains sampled closes, not the full{" "}
                  {marketDataSnapshot.timeframe === "1Day" ? "daily" : "hourly"}{" "}
                  history for this period.
                </p>
              )}
            <details className="portfolio-evidence-summary">
              <summary>
                View raw OHLCV rows ({selectedMarketDataSeries.bars.length})
              </summary>
              <div
                className="table backtest-market-data-table"
                role="table"
                aria-label={`${selectedMarketDataSeries.symbol} captured OHLCV data`}
              >
                <div className="table-row table-head" role="row">
                  <span role="columnheader">Date</span>
                  <span role="columnheader">Open</span>
                  <span role="columnheader">High</span>
                  <span role="columnheader">Low</span>
                  <span role="columnheader">Close</span>
                  <span role="columnheader">Volume</span>
                </div>
                {selectedMarketDataSeries.bars.map((bar) => (
                  <div className="table-row" key={bar.timestamp} role="row">
                    <span role="cell">
                      <time dateTime={bar.timestamp}>
                        {marketDataSnapshot.timeframe === "1Day"
                          ? formatDate(bar.timestamp.slice(0, 10))
                          : new Date(bar.timestamp).toLocaleString()}
                      </time>
                    </span>
                    <span role="cell">
                      {bar.open === null
                        ? "—"
                        : formatMarketDataPrice(bar.open)}
                    </span>
                    <span role="cell">
                      {bar.high === null
                        ? "—"
                        : formatMarketDataPrice(bar.high)}
                    </span>
                    <span role="cell">
                      {bar.low === null
                        ? "—"
                        : formatMarketDataPrice(bar.low)}
                    </span>
                    <span role="cell">
                      {formatMarketDataPrice(bar.close)}
                    </span>
                    <span role="cell">{bar.volume.toLocaleString()}</span>
                  </div>
                ))}
              </div>
            </details>
          </>
        )}
      </section>

      <details className="portfolio-evidence-summary">
        <summary>
          Result checks · {backtestHealthReadyCount}/
          {backtestHealthItems.length} ready
        </summary>
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Backtest Result Health</h3>
            <p className="body-copy">
              Confirm completion, loaded detail data, provider evidence, data
              quality, and warnings before comparison review.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={`${backtestHealthReadyCount}/${backtestHealthItems.length} ready`}
              tone={
                backtestHealthReadyCount === backtestHealthItems.length
                  ? "good"
                  : "neutral"
              }
            />
            <StatusChip
              label={getReadinessSummaryLabel(backtestHealthItems)}
              tone={
                backtestHealthErrorCount > 0
                  ? "danger"
                  : backtestHealthBlockerCount > 0
                    ? "warn"
                    : "good"
              }
            />
          </div>
        </div>
        <CompactReadinessGrid
          className="backtest-result-health-grid"
          items={backtestHealthItems}
          onNavigate={onNavigate}
        />
        <div className="backtest-result-health-footer">
          <span>
            {nextBacktestHealthItem
              ? `Next: ${nextBacktestHealthItem.label} - ${nextBacktestHealthItem.statusLabel}`
              : "Backtest result is ready for comparison review."}
          </span>
          <button
            onClick={() =>
              onNavigate(nextBacktestHealthItem?.targetScreen ?? "leaderboard")
            }
            type="button"
          >
            {nextBacktestHealthItem?.actionLabel ?? "Open leaderboard"}
          </button>
        </div>
      </section>
      </details>

      <div className="two-column">
        <section className="surface">
          <h3>Performance Metrics</h3>
          <dl className="definition-list">
            <div>
              <dt>Total return</dt>
              <dd>{backtest.totalReturn}</dd>
            </div>
            <div>
              <dt>Annualized return</dt>
              <dd>{backtest.annualizedReturn}</dd>
            </div>
            <div>
              <dt>Sharpe ratio</dt>
              <dd>{backtest.sharpe}</dd>
            </div>
            <div>
              <dt>Max drawdown</dt>
              <dd>{backtest.maxDrawdown}</dd>
            </div>
            <div>
              <dt>Turnover</dt>
              <dd>{backtest.turnover}</dd>
            </div>
            <div>
              <dt>Benchmark delta</dt>
              <dd>{backtest.benchmarkDelta}</dd>
            </div>
            <div>
              <dt>Benchmark return</dt>
              <dd>
                {backtest.benchmarkReturnPct == null
                  ? "n/a"
                  : formatPercent(backtest.benchmarkReturnPct)}
              </dd>
            </div>
          </dl>
        </section>

        <section className="surface">
          <h3>Cash Exposure</h3>
          <dl className="definition-list">
            <div>
              <dt>Time in cash</dt>
              <dd>{backtest.timeInCash}</dd>
            </div>
            <div>
              <dt>Decision counts</dt>
              <dd>{backtest.decisionCounts}</dd>
            </div>
            <div>
              <dt>Bar count</dt>
              <dd>{backtest.barCount}</dd>
            </div>
            <div>
              <dt>Target stock allocation</dt>
              <dd>
                {backtest.targetStockAllocationPct == null
                  ? "n/a"
                  : formatPercent(backtest.targetStockAllocationPct)}
              </dd>
            </div>
            <div>
              <dt>Warning</dt>
              <dd>{backtest.warning}</dd>
            </div>
          </dl>
        </section>
      </div>

      <section className="surface">
        <h3>Trade Ledger</h3>
        {detailError && <div className="login-error">{detailError}</div>}
        <div className="table">
          <div className="table-row table-head">
            <span>Time</span>
            <span>Side</span>
            <span>Quantity</span>
            <span>Price</span>
            <span>Notional</span>
            <span>Cash after</span>
            <span>Reason</span>
          </div>
          {isLoadingDetail && (
            <div className="table-row">
              <span>Loading trades from API</span>
              <span />
              <span />
              <span />
              <span />
              <span />
              <span />
            </div>
          )}
          {!isLoadingDetail &&
            trades.map((trade) => (
              <div className="table-row" key={trade.tradeId}>
                <span>
                  {formatDate(
                    marketDataSnapshot?.timeframe === "1Hour"
                      ? trade.executedAt
                      : trade.executedAt.slice(0, 10),
                  )}
                </span>
                <span>
                  <StatusChip
                    label={trade.side}
                    tone={trade.side === "buy" ? "good" : "warn"}
                  />
                </span>
                <span>{trade.quantity.toFixed(4)}</span>
                <span>{formatCurrency(trade.price)}</span>
                <span>{formatCurrency(trade.notional)}</span>
                <span>{formatCurrency(trade.cashBalanceAfter)}</span>
                <span>{trade.reasonCodes[0]}</span>
              </div>
            ))}
        </div>
      </section>

      <section className="surface">
        <h3>Equity Curve</h3>
        <AreaChart
          data={equityChartData}
          loading={isLoadingDetail}
          error={detailError}
          emptyMessage="No equity curve returned"
          height={200}
        />
      </section>

      <section className="surface">
        <h3>Drawdown Chart</h3>
        <HistogramChart
          data={drawdownChartData}
          loading={isLoadingDetail}
          error={detailError}
          emptyMessage="No drawdown data returned"
          height={150}
        />
      </section>

      <section className="surface">
        <h3>Cash Exposure</h3>
        <LineChart
          data={cashExposureChartData}
          loading={isLoadingDetail}
          error={detailError}
          emptyMessage="No cash exposure data returned"
          height={150}
          color="#8a5a00"
        />
      </section>

      <section className="surface">
        <h3>Provider Evidence</h3>
        <dl className="definition-list">
          <div>
            <dt>Input hash</dt>
            <dd>{backtest.inputHash}</dd>
          </div>
          <div>
            <dt>Request ID</dt>
            <dd>{backtest.requestId}</dd>
          </div>
          <div>
            <dt>Market-data snapshot</dt>
            <dd>{backtest.marketDataSnapshotId ?? "Not available"}</dd>
          </div>
          <div>
            <dt>Snapshot content hash</dt>
            <dd>{backtest.marketDataContentHash ?? "Not available"}</dd>
          </div>
          <div>
            <dt>Snapshot retention</dt>
            <dd>
              {backtest.marketDataRetentionDays == null
                ? "Not available"
                : `${backtest.marketDataRetentionDays} days`}
            </dd>
          </div>
          <div>
            <dt>Bound strategy definition</dt>
            <dd>
              {backtest.strategyDefinition
                ? JSON.stringify(backtest.strategyDefinition)
                : "Not available"}
            </dd>
          </div>
          <div>
            <dt>Missing data flags</dt>
            <dd className="status-stack">
              {backtest.missingDataFlags.length > 0 ? (
                backtest.missingDataFlags.map((flag) => (
                  <StatusChip key={flag} label={flag} tone="warn" />
                ))
              ) : (
                <StatusChip label="None" />
              )}
            </dd>
          </div>
        </dl>
      </section>
    </div>
  );
}

// Order Preview Screen
function OrderPreviewScreen({
  strategy,
  connectedAccount,
  onNavigate,
}: {
  strategy?: Strategy;
  connectedAccount?: ConnectedAccount;
  onNavigate: (screen: ScreenId) => void;
}) {
  if (!strategy || !connectedAccount) {
    return <EmptyState label="Select a strategy and account for preview." />;
  }

  const decision = buildDecisionSummary(strategy, connectedAccount);
  if (!decision) {
    return <EmptyState label="No order preview available for this strategy." />;
  }

  const previewApproved = decision.orderIntentAllowed;
  const previewReadinessItems = buildDecisionPreviewReadinessItems(decision);
  const readinessById = new Map(
    previewReadinessItems.map((item) => [item.id, item]),
  );
  const previewActionItems: WorkflowReadinessItem[] = [
    {
      id: "fresh-data",
      label: "Fresh data",
      description:
        readinessById.get("data")?.description ??
        "Refresh portfolio data before generating a preview.",
      status: readinessById.get("data")?.status ?? "blocked",
      statusLabel: readinessById.get("data")?.statusLabel ?? "missing",
      targetScreen: "portfolio-snapshots",
      actionLabel: "Review snapshots",
    },
    {
      id: "risk-gates",
      label: "Risk gates",
      description:
        readinessById.get("risk")?.description ??
        "Risk checks are required before preview approval.",
      status: readinessById.get("risk")?.status ?? "blocked",
      statusLabel: readinessById.get("risk")?.statusLabel ?? "blocked",
      targetScreen: "risk-guardrails",
      actionLabel: "Review risk",
    },
    {
      id: "confidence-evidence",
      label: "Confidence evidence",
      description:
        readinessById.get("confidence")?.description ??
        "Confidence evidence must be available before preview approval.",
      status: readinessById.get("confidence")?.status ?? "pending",
      statusLabel: readinessById.get("confidence")?.statusLabel ?? "pending",
      targetScreen: "confidence-center",
      actionLabel: "Open confidence",
    },
    {
      id: "cash-buffer",
      label: "Cash buffer",
      description: previewApproved
        ? "Projected cash allocation clears the preview buffer."
        : "INSUFFICIENT_CASH_AFTER_BUFFER is blocking this preview.",
      status: previewApproved ? "complete" : "blocked",
      statusLabel: previewApproved ? "passed" : "blocked",
      targetScreen: "connected-accounts",
      actionLabel: "Review account",
    },
    {
      id: "approval-action",
      label: "Approval action",
      description: previewApproved
        ? "Preview passed and can move to approval."
        : "No submit action is available for a rejected preview.",
      status: previewApproved ? "pending" : "blocked",
      statusLabel: previewApproved ? "ready" : "locked",
      targetScreen: "order-approval",
      actionLabel: "Open approval",
    },
  ];
  const previewReadyCount = previewActionItems.filter(
    (item) => item.status === "complete",
  ).length;
  const nextPreviewItem = previewActionItems.find(
    (item) => item.status !== "complete",
  );

  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="Strategy" value={strategy.name} />
        <Metric label="Account" value={connectedAccount.nickname} />
        <Metric
          label="Preview status"
          value={
            <StatusChip
              label={previewApproved ? "approved" : "rejected"}
              tone={previewApproved ? "good" : "warn"}
            />
          }
        />
        <Metric label="Side" value={decision.action} />
      </div>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Order Preview Action Summary</h3>
            <p className="body-copy">
              Resolve blockers before a rejected preview can move to approval.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={`${previewReadyCount}/${previewActionItems.length} ready`}
              tone={
                previewReadyCount === previewActionItems.length
                  ? "good"
                  : "neutral"
              }
            />
            <StatusChip
              label={getReadinessSummaryLabel(previewActionItems)}
              tone={getReadinessSummaryTone(previewActionItems)}
            />
          </div>
        </div>
        <CompactReadinessGrid
          className="order-preview-action-grid"
          items={previewActionItems}
          onNavigate={onNavigate}
        />
        <div className="order-preview-action-footer">
          <span>
            {nextPreviewItem
              ? `Next: ${nextPreviewItem.label} - ${nextPreviewItem.statusLabel}`
              : "Preview is ready for approval."}
          </span>
          {nextPreviewItem && (
            <button
              onClick={() => onNavigate(nextPreviewItem.targetScreen)}
              type="button"
            >
              {nextPreviewItem.actionLabel}
            </button>
          )}
        </div>
      </section>

      <section className="surface">
        <h3>Order Intent</h3>
        <dl className="definition-list">
          <div>
            <dt>Symbol</dt>
            <dd>{strategy.universeSymbols[0]}</dd>
          </div>
          <div>
            <dt>Side</dt>
            <dd>{decision?.action === "BUY" ? "buy" : "sell"}</dd>
          </div>
          <div>
            <dt>Estimated notional</dt>
            <dd>{formatCurrency(connectedAccount.equity * 0.5)}</dd>
          </div>
          <div>
            <dt>Estimated cash impact</dt>
            <dd>{formatCurrency(-connectedAccount.equity * 0.5)}</dd>
          </div>
        </dl>
      </section>

      <section className="surface">
        <h3>Projected Allocation</h3>
        <div className="table compact">
          <div className="table-row table-head">
            <span>Symbol</span>
            <span>Current</span>
            <span>Projected</span>
            <span>Target</span>
          </div>
          {decision?.allocationDrift.map((a) => (
            <div className="table-row" key={a.symbol}>
              <span>{a.symbol}</span>
              <span>{formatPercent(a.currentAllocationPct)}</span>
              <span>{formatPercent(a.targetAllocationPct)}</span>
              <span>{formatPercent(a.targetAllocationPct)}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="surface">
        <h3>Gate Summary</h3>
        <div className="table compact">
          <div className="table-row table-head">
            <span>Gate</span>
            <span>Status</span>
            <span>Reason</span>
          </div>
          {[
            "decision",
            "confidence",
            "portfolio",
            "account",
            "cash",
            "asset",
          ].map((gate) => (
            <div className="table-row" key={gate}>
              <span>{gate}</span>
              <span>
                <StatusChip
                  label={
                    previewApproved
                      ? "passed"
                      : gate === "cash"
                        ? "blocked"
                        : "passed"
                  }
                  tone={
                    previewApproved ? "good" : gate === "cash" ? "warn" : "good"
                  }
                />
              </span>
              <span>
                {!previewApproved && gate === "cash"
                  ? "INSUFFICIENT_CASH_AFTER_BUFFER"
                  : "—"}
              </span>
            </div>
          ))}
        </div>
        {!previewApproved && (
          <div className="data-list wide">
            <span>INSUFFICIENT_CASH_AFTER_BUFFER</span>
            <span>No submit action for rejected preview</span>
          </div>
        )}
      </section>

      {previewApproved && (
        <div className="action-row">
          <button onClick={() => onNavigate("order-approval")} type="button">
            Proceed to approval
          </button>
        </div>
      )}
    </div>
  );
}

// Order Approval Screen
function OrderApprovalScreen({
  strategy,
  profile,
}: {
  strategy?: Strategy;
  profile: UserProfile;
}) {
  const [approvalAcknowledged, setApprovalAcknowledged] = useState(false);

  if (!strategy) {
    return <EmptyState label="No order preview available for approval." />;
  }

  const previewId = `prev-${strategy.strategyVersionId}`;
  const decisionRunId = `dec-${strategy.strategyVersionId}`;
  const clientOrderId = `co-${previewId}`;
  const approvalChecklist = [
    {
      id: "preview",
      label: "Preview evidence",
      description: `${previewId} is tied to ${decisionRunId}.`,
      statusLabel: "reviewed",
    },
    {
      id: "confidence",
      label: "Confidence snapshot",
      description: `${strategy.latestConfidence.label} confidence at ${strategy.latestConfidence.score}/100.`,
      statusLabel: strategy.latestConfidence.status,
    },
    {
      id: "risk",
      label: "Risk controls",
      description: `${strategy.riskRules.length} strategy risk rules remain attached to this order.`,
      statusLabel: "attached",
    },
    {
      id: "paper",
      label: "Execution scope",
      description:
        "Approval submits a paper order and does not authorize live-money execution.",
      statusLabel: "paper only",
    },
  ];

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Approval Confirmation</h3>
            <p className="body-copy">
              Review the evidence below and acknowledge the paper-order scope
              before submission.
            </p>
          </div>
          <StatusChip
            label={
              approvalAcknowledged ? "acknowledged" : "acknowledgment required"
            }
            tone={approvalAcknowledged ? "good" : "warn"}
          />
        </div>

        <div className="approval-checklist-grid">
          {approvalChecklist.map((item) => (
            <div className="approval-checklist-card" key={item.id}>
              <div>
                <strong>{item.label}</strong>
                <p>{item.description}</p>
              </div>
              <StatusChip label={item.statusLabel} tone="neutral" />
            </div>
          ))}
        </div>

        <dl className="definition-list">
          <div>
            <dt>Preview ID</dt>
            <dd>{previewId}</dd>
          </div>
          <div>
            <dt>Decision run ID</dt>
            <dd>{decisionRunId}</dd>
          </div>
          <div>
            <dt>Strategy version ID</dt>
            <dd>{strategy.strategyVersionId}</dd>
          </div>
          <div>
            <dt>Confidence snapshot ID</dt>
            <dd>{strategy.latestConfidence.confidenceId}</dd>
          </div>
          <div>
            <dt>Symbol</dt>
            <dd>{strategy.universeSymbols[0]}</dd>
          </div>
          <div>
            <dt>Side</dt>
            <dd>buy</dd>
          </div>
          <div>
            <dt>Risk rules</dt>
            <dd className="status-stack">
              {strategy.riskRules.map((rule) => (
                <StatusChip key={rule} label={rule} tone="neutral" />
              ))}
            </dd>
          </div>
          <div>
            <dt>Approver</dt>
            <dd>
              {profile.displayName} ({profile.userId})
            </dd>
          </div>
          <div>
            <dt>Client order ID</dt>
            <dd>{clientOrderId}</dd>
          </div>
        </dl>

        <label className="approval-acknowledgment">
          <input
            checked={approvalAcknowledged}
            onChange={(event) => setApprovalAcknowledged(event.target.checked)}
            type="checkbox"
          />
          <span>
            I reviewed the preview, confidence snapshot, risk rules, and paper
            execution scope for this order.
          </span>
        </label>

        <div className="action-row">
          <button disabled={!approvalAcknowledged} type="button">
            Approve and submit
          </button>
          <button className="secondary-action" type="button">
            Cancel
          </button>
        </div>
      </section>
    </div>
  );
}

// Paper Orders Screen
function PaperOrdersScreen({
  deployments,
  onNavigate,
}: {
  deployments: Deployment[];
  onNavigate: (screen: ScreenId) => void;
}) {
  const allOrders = deployments.flatMap((d) =>
    d.paperOrders.map((o) => ({
      ...o,
      deploymentId: d.id,
      strategyName: d.strategyName,
    })),
  );

  if (allOrders.length === 0) {
    return <EmptyState label="No paper orders submitted yet." />;
  }

  const openOrders = allOrders.filter(
    (order) =>
      order.status === "accepted" || order.status === "partially_filled",
  );
  const exceptionOrders = allOrders.filter(
    (order) => order.status === "rejected" || order.status === "cancelled",
  );
  const rejectedOrders = exceptionOrders.filter(
    (order) => order.status === "rejected",
  );
  const cancelledOrders = exceptionOrders.filter(
    (order) => order.status === "cancelled",
  );
  const filledOrders = allOrders.filter((order) => order.status === "filled");
  const unreconciledOrders = allOrders.filter((order) => !order.reconciledAt);
  const missingApprovalOrders = allOrders.filter(
    (order) => !order.approverUserId,
  );
  const latestOrder = [...allOrders].sort(
    (left, right) =>
      new Date(right.submittedAt).getTime() -
      new Date(left.submittedAt).getTime(),
  )[0];
  const orderTriageItems: WorkflowReadinessItem[] = [
    {
      id: "queue-coverage",
      label: "Queue coverage",
      description: `${allOrders.length} submitted paper order${allOrders.length === 1 ? "" : "s"} are visible across ${deployments.length} deployment${deployments.length === 1 ? "" : "s"}.`,
      status: allOrders.length > 0 ? "complete" : "blocked",
      statusLabel: `${allOrders.length} orders`,
      targetScreen: "paper-deployments",
      actionLabel: "Review deployments",
    },
    {
      id: "active-orders",
      label: "Active orders",
      description:
        openOrders.length === 0
          ? "No accepted or partially filled orders are waiting in the queue."
          : `${openOrders.length} order${openOrders.length === 1 ? "" : "s"} need fill monitoring.`,
      status: openOrders.length === 0 ? "complete" : "pending",
      statusLabel:
        openOrders.length === 0 ? "clear" : `${openOrders.length} open`,
      targetScreen: "paper-order-detail",
      actionLabel: "Open order detail",
    },
    {
      id: "exceptions",
      label: "Exceptions",
      description:
        exceptionOrders.length === 0
          ? "No rejected or cancelled paper orders are in the current queue."
          : `${exceptionOrders.length} rejected or cancelled order${exceptionOrders.length === 1 ? "" : "s"} need review.`,
      status:
        rejectedOrders.length > 0
          ? "error"
          : cancelledOrders.length > 0
            ? "blocked"
            : "complete",
      statusLabel:
        exceptionOrders.length === 0
          ? "none"
          : `${exceptionOrders.length} exceptions`,
      targetScreen: "paper-order-detail",
      actionLabel: "Review exceptions",
    },
    {
      id: "reconciliation",
      label: "Reconciliation",
      description:
        unreconciledOrders.length === 0
          ? `${filledOrders.length} filled order${filledOrders.length === 1 ? "" : "s"} reconciled.`
          : `${unreconciledOrders.length} order${unreconciledOrders.length === 1 ? "" : "s"} still need reconciliation.`,
      status: unreconciledOrders.length === 0 ? "complete" : "pending",
      statusLabel:
        unreconciledOrders.length === 0
          ? "reconciled"
          : `${unreconciledOrders.length} pending`,
      targetScreen: "paper-order-detail",
      actionLabel: "Open reconciliation",
    },
    {
      id: "approval-lineage",
      label: "Approval lineage",
      description:
        missingApprovalOrders.length === 0
          ? "Every queued order has an approver recorded."
          : `${missingApprovalOrders.length} order${missingApprovalOrders.length === 1 ? "" : "s"} are missing approver lineage.`,
      status: missingApprovalOrders.length === 0 ? "complete" : "blocked",
      statusLabel: missingApprovalOrders.length === 0 ? "complete" : "missing",
      targetScreen: "order-approval",
      actionLabel: "Review approval",
    },
  ];
  const nextOrderTriageItem = orderTriageItems.find(
    (item) => item.status !== "complete",
  );

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Paper Orders Queue Triage</h3>
            <p className="body-copy">
              Prioritize active fills, exceptions, reconciliation gaps, and
              approval lineage before audit review.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={`${openOrders.length} active`}
              tone={openOrders.length > 0 ? "neutral" : "good"}
            />
            <StatusChip
              label={`${exceptionOrders.length} exceptions`}
              tone={
                rejectedOrders.length > 0
                  ? "danger"
                  : cancelledOrders.length > 0
                    ? "warn"
                    : "good"
              }
            />
          </div>
        </div>
        <CompactReadinessGrid
          className="paper-order-triage-grid"
          items={orderTriageItems}
          onNavigate={onNavigate}
        />
        <div className="paper-order-triage-footer">
          <span>
            {nextOrderTriageItem
              ? `Next: ${nextOrderTriageItem.label} - ${nextOrderTriageItem.statusLabel}`
              : `Queue clear for audit review. Latest order: ${latestOrder.clientOrderId}.`}
          </span>
          {nextOrderTriageItem && (
            <button
              onClick={() => onNavigate(nextOrderTriageItem.targetScreen)}
              type="button"
            >
              {nextOrderTriageItem.actionLabel}
            </button>
          )}
        </div>
      </section>

      <section className="surface">
        <h3>Paper Orders List</h3>
        <div className="table paper-orders-table">
          <div className="table-row table-head">
            <span>Client order ID</span>
            <span>Symbol</span>
            <span>Side</span>
            <span>Notional</span>
            <span>Status</span>
            <span>Filled qty</span>
            <span>Avg price</span>
            <span>Approver</span>
            <span>Reconciled</span>
          </div>
          {allOrders.map((order) => (
            <div className="table-row" key={order.clientOrderId}>
              <span>{order.clientOrderId}</span>
              <span>{order.symbol}</span>
              <span>{order.side}</span>
              <span>{order.notional}</span>
              <span>
                <StatusChip
                  label={order.status}
                  tone={
                    order.status === "filled"
                      ? "good"
                      : order.status === "rejected"
                        ? "danger"
                        : "neutral"
                  }
                />
              </span>
              <span>{order.filledQuantity}</span>
              <span>{order.averageFillPrice}</span>
              <span>{order.approverUserId}</span>
              <span>
                <StatusChip
                  label={order.reconciledAt ? "reconciled" : "pending"}
                  tone={order.reconciledAt ? "good" : "warn"}
                />
              </span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

type PaperPerformanceCandle = {
  time: Time;
  open: number;
  high: number;
  low: number;
  close: number;
};

function priceHistoryToCandles(
  priceHistory: PriceHistory,
): PaperPerformanceCandle[] {
  return priceHistory.bars.map((bar) => ({
    time: marketDateOnly(bar.timestamp) as Time,
    open: bar.open,
    high: bar.high,
    low: bar.low,
    close: bar.close,
  }));
}

// Paper Order Detail Screen
function PaperOrderDetailScreen({
  accountId,
  deployment,
  token,
}: {
  accountId: string;
  deployment?: Deployment;
  token?: string | null;
}) {
  const order = deployment?.paperOrders[0];
  const [priceHistory, setPriceHistory] = useState<PriceHistory | null>(null);
  const [isPriceHistoryLoading, setIsPriceHistoryLoading] = useState(false);
  const [priceHistoryError, setPriceHistoryError] = useState("");
  const [selectedPriceHistoryPeriod, setSelectedPriceHistoryPeriod] =
    useState<PriceHistoryPeriod>("1Y");
  const [requestedPriceHistoryRange, setRequestedPriceHistoryRange] =
    useState<PriceHistoryRange | null>(null);
  const [priceHistoryRequestAttempt, setPriceHistoryRequestAttempt] =
    useState(0);

  useEffect(() => {
    const symbol = order?.symbol;
    const orderDate = marketDateOnly(order?.submittedAt ?? "");
    if (!accountId || !symbol || symbol === "UNKNOWN" || !orderDate) {
      setPriceHistory(null);
      setPriceHistoryError("");
      setRequestedPriceHistoryRange(null);
      setIsPriceHistoryLoading(false);
      return;
    }

    let isCurrent = true;
    const requestedRange = paperOrderPriceHistoryRange(
      selectedPriceHistoryPeriod,
    );
    const { startDate, endDate } = requestedRange;

    setRequestedPriceHistoryRange(requestedRange);
    setPriceHistory(null);
    setIsPriceHistoryLoading(true);
    setPriceHistoryError("");
    void stakesApi
      .priceHistory(accountId, symbol, startDate, endDate, token)
      .then((response) => {
        if (isCurrent) {
          setPriceHistory(response);
        }
      })
      .catch((error) => {
        if (isCurrent) {
          setPriceHistory(null);
          setPriceHistoryError(
            error instanceof Error
              ? error.message
              : "Unable to load market data.",
          );
        }
      })
      .finally(() => {
        if (isCurrent) {
          setIsPriceHistoryLoading(false);
        }
      });

    return () => {
      isCurrent = false;
    };
  }, [
    accountId,
    order?.paperOrderId,
    order?.submittedAt,
    order?.symbol,
    priceHistoryRequestAttempt,
    selectedPriceHistoryPeriod,
    token,
  ]);

  const performanceData = useMemo(
    () => (priceHistory ? priceHistoryToCandles(priceHistory) : []),
    [priceHistory],
  );

  if (!deployment || !order) {
    return <EmptyState label="No paper order selected." />;
  }

  const isTerminalBlocked =
    order.status === "rejected" || order.status === "cancelled";
  const terminalWorkflowStatus =
    order.status === "rejected"
      ? ("error" as const)
      : order.status === "cancelled"
        ? ("blocked" as const)
        : null;
  const hasFill =
    order.status === "filled" || order.status === "partially_filled";
  const isReconciled = Boolean(order.reconciledAt);
  const marketDataLabel = priceHistory
    ? `${priceHistory.dataStatus} · ${priceHistory.bars.length} bars`
    : isPriceHistoryLoading
      ? "loading"
      : priceHistoryError
        ? "unavailable"
        : "not loaded";
  const marketDataTone = priceHistory
    ? priceHistory.dataStatus === "fresh"
      ? "good"
      : priceHistory.dataStatus === "stale" ||
          priceHistory.dataStatus === "incomplete"
        ? "warn"
        : "neutral"
    : priceHistoryError
      ? "warn"
      : "neutral";
  const usesStaticMarketData = priceHistory?.warnings.includes(
    "STATIC_MARKET_DATA_FALLBACK",
  );
  const lifecycleSteps = [
    {
      id: "submitted",
      label: "Submitted",
      description: "Approval generated a deterministic paper client order ID.",
      status: "complete" as const,
      timestamp: order.submittedAt,
    },
    {
      id: "broker",
      label: "Broker status",
      description: isTerminalBlocked
        ? "Broker returned a terminal blocked status for this paper order."
        : "Broker accepted the order for paper execution tracking.",
      status: terminalWorkflowStatus ?? "complete",
      timestamp: order.status,
    },
    {
      id: "fill",
      label: "Fill capture",
      description: hasFill
        ? `${order.filledQuantity} filled at ${order.averageFillPrice}.`
        : "Fill details are still pending from the broker.",
      status: hasFill
        ? ("complete" as const)
        : terminalWorkflowStatus ?? "pending",
      timestamp: hasFill ? order.averageFillPrice : "pending",
    },
    {
      id: "reconciliation",
      label: "Reconciliation",
      description: isReconciled
        ? "Order fill was reconciled back into the portfolio record."
        : "Reconcile the fill before treating portfolio state as final.",
      status: isReconciled
        ? ("complete" as const)
        : terminalWorkflowStatus ?? "pending",
      timestamp: order.reconciledAt ?? "pending",
    },
  ] as const;

  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="Client order ID" value={order.clientOrderId} />
        <Metric label="Symbol" value={order.symbol} />
        <Metric
          label="Status"
          value={
            <StatusChip
              label={order.status}
              tone={order.status === "filled" ? "good" : "neutral"}
            />
          }
        />
        <Metric label="Side" value={order.side} />
        <Metric label="Notional" value={order.notional} />
        <Metric
          label="Reconciliation"
          value={
            <StatusChip
              label={isReconciled ? "reconciled" : "pending"}
              tone={isReconciled ? "good" : "warn"}
            />
          }
        />
      </div>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Reconciliation Timeline</h3>
            <p className="body-copy">
              Follow the paper order from approval through fill capture and
              portfolio reconciliation.
            </p>
          </div>
          <StatusChip
            label={isReconciled ? "complete" : "needs review"}
            tone={isReconciled ? "good" : "warn"}
          />
        </div>
        <div className="order-lifecycle-grid">
          {lifecycleSteps.map((step, index) => (
            <div
              className={`order-lifecycle-card ${step.status}`}
              key={step.id}
            >
              <span className="order-lifecycle-index">{index + 1}</span>
              <div>
                <strong>{step.label}</strong>
                <p>{step.description}</p>
              </div>
              <div className="order-lifecycle-foot">
                <StatusChip
                  label={step.status}
                  tone={getReadinessTone(step.status)}
                />
                <span>{step.timestamp}</span>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="surface">
        <h3>Fill Summary</h3>
        <dl className="definition-list">
          <div>
            <dt>Filled quantity</dt>
            <dd>{order.filledQuantity}</dd>
          </div>
          <div>
            <dt>Average fill price</dt>
            <dd>{order.averageFillPrice}</dd>
          </div>
          <div>
            <dt>Submitted at</dt>
            <dd>{order.submittedAt}</dd>
          </div>
          <div>
            <dt>Reconciled at</dt>
            <dd>{order.reconciledAt ?? "pending"}</dd>
          </div>
        </dl>
      </section>

      <section className="surface">
        <h3>Lineage</h3>
        <dl className="definition-list">
          <div>
            <dt>Strategy</dt>
            <dd>
              {deployment.strategyName} {deployment.strategyVersion}
            </dd>
          </div>
          <div>
            <dt>Executed symbol</dt>
            <dd>{order.symbol}</dd>
          </div>
          <div>
            <dt>Paper order ID</dt>
            <dd>{order.paperOrderId}</dd>
          </div>
          <div>
            <dt>Strategy ID</dt>
            <dd>{order.strategyId}</dd>
          </div>
          <div>
            <dt>Strategy version ID</dt>
            <dd>{order.strategyVersionId}</dd>
          </div>
          <div>
            <dt>Decision ID</dt>
            <dd>{order.decisionId}</dd>
          </div>
          <div>
            <dt>Preview ID</dt>
            <dd>{order.previewId}</dd>
          </div>
          <div>
            <dt>Confidence snapshot ID</dt>
            <dd>{order.confidenceId}</dd>
          </div>
          <div>
            <dt>Provider requests</dt>
            <dd className="status-stack">
              {order.providerRequestMetadata.length > 0
                ? order.providerRequestMetadata.map((request) => (
                    <span key={request.requestId}>
                      {request.provider} · {request.requestId} ·{" "}
                      {request.endpoint}
                    </span>
                  ))
                : "none recorded"}
            </dd>
          </div>
          <div>
            <dt>Approver</dt>
            <dd>{order.approverUserId}</dd>
          </div>
          <div>
            <dt>Connected account</dt>
            <dd>
              {deployment.connectedAccountName} (
              {order.connectedFinancialAccountId})
            </dd>
          </div>
        </dl>
      </section>

      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Market Context</h3>
            <p className="body-copy">
              Real market price history for {order.symbol}. The fill and
              reconciliation values above remain the source of truth for this
              paper order.
            </p>
          </div>
          <div className="status-stack">
            <StatusChip
              label={`Market data: ${marketDataLabel}`}
              tone={marketDataTone}
            />
            {usesStaticMarketData && (
              <StatusChip label="static fallback" tone="warn" />
            )}
            {priceHistoryError && (
              <button
                disabled={isPriceHistoryLoading}
                onClick={() =>
                  setPriceHistoryRequestAttempt((attempt) => attempt + 1)
                }
                type="button"
              >
                Retry price history
              </button>
            )}
          </div>
        </div>
        <div className="chart-controls">
          <PriceHistoryPeriodSelector
            period={selectedPriceHistoryPeriod}
            onSelect={setSelectedPriceHistoryPeriod}
          />
        </div>
        {requestedPriceHistoryRange && (
          <div
            aria-label="Price chart period"
            className="chart-lineage-context"
            role="group"
          >
            <span>
              Requested period {requestedPriceHistoryRange.startDate} through{" "}
              {requestedPriceHistoryRange.endDate}
            </span>
          </div>
        )}
        <CandlestickChart
          data={performanceData}
          emptyMessage="No market data is available for this symbol and period."
          error={
            priceHistoryError
              ? `Market data unavailable: ${priceHistoryError}`
              : undefined
          }
          height={180}
          loading={isPriceHistoryLoading}
          contextLabel={`Symbol: ${order.symbol} · Strategy: ${deployment.strategyName} ${deployment.strategyVersion} · Market data: ${marketDataLabel}`}
        />
        {priceHistory?.warnings.length ? (
          <p className="body-copy" style={{ marginTop: 12 }}>
            Data note: {priceHistory.warnings.join(" · ")}
          </p>
        ) : null}
      </section>

      <div className="action-row">
        <button disabled={isReconciled || isTerminalBlocked} type="button">
          {isReconciled ? "Reconciled" : "Reconcile"}
        </button>
      </div>
    </div>
  );
}

function OperationsAttentionQueue({
  items,
  onNavigate,
}: {
  items: OperationsAttentionItem[];
  onNavigate: (screen: ScreenId) => void;
}) {
  const readyCount = items.filter((item) => item.status === "complete").length;
  const blockerCount = items.filter(
    (item) => item.status === "blocked" || item.status === "error",
  ).length;
  const errorCount = items.filter((item) => item.status === "error").length;
  const nextItem = items.find((item) => item.status !== "complete");

  return (
    <section
      className="operations-attention-panel"
      aria-label="Operations attention queue"
    >
      <div className="operations-attention-header">
        <div>
          <div className="eyebrow">Operations Attention</div>
          <h3>Items to clear before the next run</h3>
          <p className="body-copy">
            Review account safety, risk posture, failed jobs, audit evidence,
            and provider payload handling in one queue.
          </p>
        </div>
        <div className="status-stack">
          <StatusChip
            label={`${readyCount}/${items.length} clear`}
            tone={readyCount === items.length ? "good" : "neutral"}
          />
          <StatusChip
            label={getReadinessSummaryLabel(items)}
            tone={
              errorCount > 0
                ? "danger"
                : blockerCount > 0
                  ? "warn"
                  : "good"
            }
          />
        </div>
      </div>

      <CompactReadinessGrid
        className="operations-attention-grid"
        items={items}
        onNavigate={onNavigate}
      />

      <div className="operations-attention-actions">
        <span>
          {nextItem
            ? `Next: ${nextItem.label} - ${nextItem.statusLabel}`
            : "All operations attention items are clear."}
        </span>
        {nextItem && (
          <button
            onClick={() => onNavigate(nextItem.targetScreen)}
            type="button"
          >
            {nextItem.actionLabel}
          </button>
        )}
      </div>
    </section>
  );
}

function OperationsManagementScreen({
  account,
  auditEvents,
  connectedAccounts,
  pilotEnrollments,
  pilotEnrollmentError,
  jobs,
  onNavigate,
  onReleaseGateSignoff,
  providerRequests,
  releaseGates,
  retentionPolicy,
  riskChecks,
  riskPolicy,
  onUpdateSupportedStrategySymbols,
  settings,
  supportedStrategySymbols,
}: {
  account?: PlatformAccountView;
  auditEvents: AuditEvent[];
  connectedAccounts: ConnectedAccount[];
  pilotEnrollments: PilotEnrollment[];
  pilotEnrollmentError: string;
  jobs: Job[];
  onNavigate: (screen: ScreenId) => void;
  onReleaseGateSignoff: (reason: string) => Promise<void>;
  onUpdateSupportedStrategySymbols: (symbols: string[]) => Promise<void>;
  providerRequests: ProviderRequest[];
  releaseGates: ReleaseGateReadiness | null;
  retentionPolicy: RetentionPolicy | null;
  riskChecks: RiskCheck[];
  riskPolicy: RiskPolicy | null;
  settings: AccountSettings | null;
  supportedStrategySymbols: SupportedStrategySymbols | null;
}) {
  const allRequests =
    providerRequests.length > 0
      ? providerRequests
      : connectedAccounts.flatMap((connectedAccount) =>
          connectedAccount.requestMetadata.map(
            (metadata) =>
              ({
                id: metadata.requestId,
                platformAccountId: connectedAccount.platformAccountId,
                provider: metadata.provider,
                providerEnvironment: metadata.providerEnvironment,
                endpointFamily: "portfolio",
                requestType: metadata.endpoint,
                symbols: connectedAccount.positions.map(
                  (position) => position.symbol,
                ),
                timeframe: null,
                feed: null,
                adjustment: null,
                requestHash: metadata.requestId,
                responseHash: null,
                barCount: null,
                missingDataFlags: [],
                providerRequestId: metadata.requestId,
                retrievedAt: metadata.requestedAt,
                expiresAt: metadata.requestedAt,
                error: null,
                rawPayloadStored: false,
                source: metadata.source,
              }) satisfies ProviderRequest,
          ),
        );
  const visibleRiskChecks =
    riskChecks.length > 0
      ? riskChecks
      : account
        ? [
            {
              id: "risk-definition-cash",
              scope: "account",
              gate: "cash",
              status: "blocked",
              objectType: "order_preview",
              objectId: "preview",
              reasonCodes: ["INSUFFICIENT_CASH_AFTER_BUFFER"],
              evaluatedAt: "",
              platformAccountId: account.id,
            } satisfies RiskCheck,
          ]
        : [];
  const blockedRiskChecks = visibleRiskChecks.filter(
    (riskCheck) => riskCheck.status !== "passed",
  );
  const failedJobs = jobs.filter((job) => job.status === "failed");
  const latestAuditEvent = auditEvents[0];
  const [activeOperationsView, setActiveOperationsView] = useState<
    "controls" | "requests" | "settings"
  >("controls");
  const configuredStrategySymbols =
    supportedStrategySymbols?.symbols ??
    settings?.supportedStrategySymbols ??
    [];
  const fallbackStrategySymbols =
    supportedStrategySymbols?.fallbackSymbols ?? [];
  const activeStrategySymbols =
    configuredStrategySymbols.length > 0
      ? configuredStrategySymbols
      : fallbackStrategySymbols;
  const [supportedSymbolsInput, setSupportedSymbolsInput] = useState(
    configuredStrategySymbols.join(", "),
  );
  const [supportedSymbolsError, setSupportedSymbolsError] = useState("");
  const [supportedSymbolsSaved, setSupportedSymbolsSaved] = useState("");
  const [isSavingSupportedSymbols, setIsSavingSupportedSymbols] =
    useState(false);
  const [releaseSignoffReason, setReleaseSignoffReason] = useState("");
  const [releaseSignoffConfirmed, setReleaseSignoffConfirmed] = useState(false);
  const [releaseSignoffError, setReleaseSignoffError] = useState("");
  const [releaseSignoffSaved, setReleaseSignoffSaved] = useState("");

  useEffect(() => {
    setSupportedSymbolsInput(configuredStrategySymbols.join(", "));
  }, [configuredStrategySymbols.join(", ")]);

  async function saveSupportedStrategySymbols() {
    const symbols = supportedSymbolsInput
      .split(/[\s,]+/)
      .map((symbol) => symbol.trim())
      .filter(Boolean);
    setSupportedSymbolsError("");
    setSupportedSymbolsSaved("");
    setIsSavingSupportedSymbols(true);
    try {
      await onUpdateSupportedStrategySymbols(symbols);
      setSupportedSymbolsSaved("Saved");
    } catch (error) {
      setSupportedSymbolsError(
        error instanceof Error ? error.message : "Unable to save symbols.",
      );
    } finally {
      setIsSavingSupportedSymbols(false);
    }
  }

  async function submitReleaseSignoff() {
    setReleaseSignoffError("");
    setReleaseSignoffSaved("");
    try {
      await onReleaseGateSignoff(releaseSignoffReason.trim());
      setReleaseSignoffSaved("Approval recorded");
      setReleaseSignoffConfirmed(false);
    } catch (error) {
      setReleaseSignoffError(
        error instanceof Error ? error.message : "Approval was not recorded.",
      );
    }
  }

  if (!account) {
    return <EmptyState label="No platform account selected." />;
  }

  const providerRequestErrors = allRequests.filter((request) =>
    Boolean(request.error),
  );
  const rawPayloadRequests = allRequests.filter(
    (request) => request.rawPayloadStored,
  );
  const operationsAttentionItems: OperationsAttentionItem[] = [
    {
      id: "kill-switch",
      label: "Kill switch",
      description:
        account.killSwitch === "inactive"
          ? "Trading controls are inactive and the account is available for paper workflows."
          : "Kill switch is armed; pause execution work until the account is cleared.",
      status: account.killSwitch === "inactive" ? "complete" : "blocked",
      statusLabel: account.killSwitch,
      targetScreen: "risk-guardrails",
      actionLabel: "Review controls",
    },
    {
      id: "risk-checks",
      label: "Risk checks",
      description:
        blockedRiskChecks.length === 0
          ? "All visible risk checks passed."
          : `${blockedRiskChecks.length} risk check${blockedRiskChecks.length === 1 ? "" : "s"} need review.`,
      status: blockedRiskChecks.length === 0 ? "complete" : "blocked",
      statusLabel:
        blockedRiskChecks.length === 0
          ? "clear"
          : `${blockedRiskChecks.length} blocked`,
      targetScreen: "risk-guardrails",
      actionLabel: "Open risk",
    },
    {
      id: "jobs",
      label: "Jobs",
      description:
        failedJobs.length === 0
          ? "No failed jobs are currently visible for this account."
          : `${failedJobs.length} failed job${failedJobs.length === 1 ? "" : "s"} require follow-up.`,
      status: failedJobs.length === 0 ? "complete" : "error",
      statusLabel:
        failedJobs.length === 0 ? "healthy" : `${failedJobs.length} failed`,
      targetScreen: "audit-health",
      actionLabel: "Open jobs",
    },
    {
      id: "audit",
      label: "Audit evidence",
      description:
        auditEvents.length > 0
          ? `Latest action: ${latestAuditEvent?.action ?? "n/a"}.`
          : "No audit events are available for this account yet.",
      status: auditEvents.length > 0 ? "complete" : "pending",
      statusLabel: auditEvents.length > 0 ? "recorded" : "missing",
      targetScreen: "audit-health",
      actionLabel: "Open audit",
    },
    {
      id: "provider-payloads",
      label: "Provider payloads",
      description:
        providerRequestErrors.length > 0
          ? `${providerRequestErrors.length} provider request${providerRequestErrors.length === 1 ? "" : "s"} returned errors.`
          : rawPayloadRequests.length > 0
            ? `${rawPayloadRequests.length} raw payload${rawPayloadRequests.length === 1 ? "" : "s"} are stored temporarily.`
            : "Provider requests are metadata-only or have no retained raw payloads.",
      status:
        providerRequestErrors.length > 0
          ? "error"
          : rawPayloadRequests.length > 0
            ? "pending"
            : "complete",
      statusLabel:
        providerRequestErrors.length > 0
          ? "errors"
          : rawPayloadRequests.length > 0
            ? "review retention"
            : "metadata only",
      targetScreen:
        providerRequestErrors.length > 0
          ? "provider-requests"
          : "settings-retention",
      actionLabel:
        providerRequestErrors.length > 0 ? "Open requests" : "Review retention",
    },
  ];
  const blockedReleaseGates =
    releaseGates?.checks.filter((check) => check.decision === "fail") ?? [];

  return (
    <div className="stack">
      <div className="summary-grid operations-summary">
        <Metric label="Risk blocks" value={String(blockedRiskChecks.length)} />
        <Metric label="Audit events" value={String(auditEvents.length)} />
        <Metric label="Provider requests" value={String(allRequests.length)} />
        <Metric label="Failed jobs" value={String(failedJobs.length)} />
      </div>

      <section className="workspace-hero" aria-label="Operations overview">
        <div className="workspace-hero-copy">
          <span>Operations workspace</span>
          <strong>{account.name}</strong>
          <p>
            Risk policy, audit health, provider metadata, and retention controls
            are grouped as one operational control surface.
          </p>
          <div className="status-stack">
            <StatusChip
              label={`kill switch ${account.killSwitch}`}
              tone={account.killSwitch === "inactive" ? "good" : "warn"}
            />
            <StatusChip
              label={`${retentionPolicy?.auditEventsDays ?? 365}d audit`}
            />
            <StatusChip
              label={
                retentionPolicy?.rawDebugPayloadsEnabled
                  ? "raw debug enabled"
                  : "raw debug disabled"
              }
              tone={
                retentionPolicy?.rawDebugPayloadsEnabled ? "warn" : "neutral"
              }
            />
          </div>
        </div>
        <div className="workspace-metadata-grid">
          <Metric
            label="Max strategy"
            value={
              riskPolicy
                ? formatPercent(riskPolicy.maxStrategyAllocationPct)
                : account.riskLimits.maxStrategyAllocation
            }
          />
          <Metric
            label="Max position"
            value={
              riskPolicy
                ? formatPercent(riskPolicy.maxSinglePositionPct)
                : account.riskLimits.maxSinglePosition
            }
          />
          <Metric
            label="Cash buffer"
            value={
              riskPolicy
                ? formatPercent(riskPolicy.cashBufferPct)
                : account.riskLimits.minCashBuffer
            }
          />
          <Metric
            label="Confidence"
            value={
              riskPolicy ? `${riskPolicy.confidenceThreshold}/100` : "40/100"
            }
          />
        </div>
      </section>

      <section className="surface" aria-label="Live pilot release gates">
        <div className="panel-heading">
          <div>
            <h3>Live pilot and production gates</h3>
            <p className="body-copy">
              The checklist defines the controlled live scope. It never enables
              live execution by itself.
            </p>
          </div>
          <StatusChip
            label={releaseGates?.status ?? "unavailable"}
            tone={releaseGates?.status === "ready" ? "good" : "warn"}
          />
        </div>
        {releaseGates ? (
          <>
            <dl className="definition-list">
              <div>
                <dt>Pilot scope</dt>
                <dd>
                  {releaseGates.scope.assetClass} ·{" "}
                  {releaseGates.scope.durationDays} days
                </dd>
              </div>
              <div>
                <dt>Accounts</dt>
                <dd>
                  {releaseGates.scope.accountNames.join(", ") ||
                    "None selected"}
                </dd>
              </div>
              <div>
                <dt>Strategies</dt>
                <dd>
                  {releaseGates.scope.strategyNames.join(", ") ||
                    "None selected"}
                </dd>
              </div>
              <div>
                <dt>Capital limit</dt>
                <dd>
                  ${releaseGates.scope.maxCapitalUsd.toLocaleString()} total ·{" "}
                  {releaseGates.scope.maxStrategyAllocationPct}% allocation ·{" "}
                  {releaseGates.scope.maxStrategyDrawdownPct}% drawdown
                </dd>
              </div>
              <div>
                <dt>Approval record</dt>
                <dd>
                  {releaseGates.approval.status}
                  {releaseGates.approval.auditEventId
                    ? ` · ${releaseGates.approval.auditEventId}`
                    : ""}
                </dd>
              </div>
            </dl>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Gate</span>
                <span>Owner</span>
                <span>Decision</span>
                <span>Evidence</span>
              </div>
              {releaseGates.checks.map((check) => (
                <div className="table-row" key={check.id}>
                  <span>{check.label}</span>
                  <span>{check.owner}</span>
                  <span>
                    <StatusChip
                      label={check.decision}
                      tone={check.decision === "pass" ? "good" : "warn"}
                    />
                  </span>
                  <span>
                    {check.reasonCodes.length > 0
                      ? check.reasonCodes.join(", ")
                      : check.evidence.join(" ")}
                  </span>
                </div>
              ))}
            </div>
            <form
              className="form-grid release-signoff-form"
              onSubmit={(event) => {
                event.preventDefault();
                void submitReleaseSignoff();
              }}
            >
              <label>
                <span>Sign-off reason</span>
                <textarea
                  required
                  value={releaseSignoffReason}
                  onChange={(event) =>
                    setReleaseSignoffReason(event.target.value)
                  }
                />
              </label>
              <label className="release-signoff-confirmation">
                <input
                  checked={releaseSignoffConfirmed}
                  onChange={(event) =>
                    setReleaseSignoffConfirmed(event.target.checked)
                  }
                  type="checkbox"
                />
                <span>I confirm the release evidence and scope.</span>
              </label>
              <button
                className="release-signoff-submit"
                disabled={
                  releaseGates.status !== "ready" ||
                  !releaseSignoffConfirmed ||
                  !releaseSignoffReason.trim()
                }
                type="submit"
              >
                Record production sign-off
              </button>
            </form>
            {blockedReleaseGates.length > 0 && (
              <p className="body-copy">
                {blockedReleaseGates.length} gate
                {blockedReleaseGates.length === 1 ? "" : "s"} must pass before
                sign-off.
              </p>
            )}
            {releaseSignoffSaved && <p>{releaseSignoffSaved}</p>}
            {releaseSignoffError && <p>{releaseSignoffError}</p>}
          </>
        ) : (
          <EmptyState label="Release-gate readiness is not available for this account." />
        )}
      </section>

      <section className="surface" aria-label="Pilot enrollment state">
        <div className="panel-heading">
          <div>
            <h3>Pilot enrollment state</h3>
            <p className="body-copy">
              Read-only enrollment state, limits, expiry, approver, and
              blockers.
            </p>
          </div>
          <span className="step-indicator">
            {pilotEnrollments.length} enrollment
            {pilotEnrollments.length === 1 ? "" : "s"}
          </span>
        </div>
        {pilotEnrollmentError ? (
          <p className="body-copy error-message" role="alert">
            Pilot enrollment state unavailable: {pilotEnrollmentError}
          </p>
        ) : pilotEnrollments.length > 0 ? (
          <div className="table compact">
            <div className="table-row table-head">
              <span>Status</span>
              <span>Scope</span>
              <span>Limits</span>
              <span>Expiry / approver</span>
              <span>Blockers</span>
            </div>
            {pilotEnrollments.map((enrollment) => (
              <div className="table-row" key={enrollment.id}>
                <span>
                  <StatusChip
                    label={enrollment.status}
                    tone={enrollment.status === "active" ? "good" : "warn"}
                  />
                </span>
                <span>
                  {enrollment.connectedFinancialAccountIds.join(", ")} ·{" "}
                  {enrollment.strategyVersionIds.join(", ")}
                </span>
                <span>
                  ${enrollment.capitalLimitUsd.toLocaleString()} ·{" "}
                  {enrollment.maxStrategyAllocationPct}% allocation ·{" "}
                  {enrollment.maxDrawdownPct}% drawdown
                </span>
                <span>
                  {enrollment.expiresAt} · {enrollment.activatedBy}
                </span>
                <span>
                  {enrollment.blockerReasonCodes.join(", ") || "None"}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <EmptyState label="No pilot enrollment has been recorded for this account." />
        )}
      </section>

      <OperationsAttentionQueue
        items={operationsAttentionItems}
        onNavigate={onNavigate}
      />

      <TaskViewTabs
        activeId={activeOperationsView}
        onChange={(view) =>
          setActiveOperationsView(view as typeof activeOperationsView)
        }
        tabs={[
          {
            id: "controls",
            label: "Controls",
            description: "Risk, audit, and jobs",
            badge: `${blockedRiskChecks.length}`,
          },
          {
            id: "requests",
            label: "Requests",
            description: "Provider metadata",
            badge: `${allRequests.length}`,
          },
          {
            id: "settings",
            label: "Settings",
            description: "Retention and cache policy",
          },
        ]}
      />

      {activeOperationsView === "controls" && (
        <div className="two-column operations-grid">
          <section className="surface">
            <div className="panel-heading">
              <h3>Risk & Guardrails</h3>
              <span className="step-indicator">
                {visibleRiskChecks.length} checks
              </span>
            </div>
            <div className="data-list">
              <span>No margin trading</span>
              <span>No short selling</span>
              <span>US equities and ETFs only</span>
              <span>Cash buffer required</span>
            </div>
            <div className="table">
              <div className="table-row table-head">
                <span>Gate</span>
                <span>Status</span>
                <span>Object</span>
                <span>Reason code</span>
              </div>
              {visibleRiskChecks.map((riskCheck) => (
                <div className="table-row" key={riskCheck.id}>
                  <span>
                    {riskCheck.scope === "aggregate"
                      ? "Aggregate"
                      : `Account ${riskCheck.connectedFinancialAccountId ?? "unknown"}`}{" "}
                    · {riskCheck.gate}
                  </span>
                  <span>
                    <StatusChip
                      label={riskCheck.status}
                      tone={riskCheck.status === "passed" ? "good" : "danger"}
                    />
                  </span>
                  <span>
                    {riskCheck.objectType}: {riskCheck.objectId}
                  </span>
                  <span>
                    {riskCheck.reasonCodes.length > 0
                      ? riskCheck.reasonCodes.join(", ")
                      : "PASS"}
                  </span>
                </div>
              ))}
            </div>
            <div className="action-row">
              <button
                className="secondary-action"
                onClick={() => onNavigate("risk-guardrails")}
                type="button"
              >
                View risk guardrails
              </button>
            </div>
          </section>

          <section className="surface">
            <div className="panel-heading">
              <h3>Audit & Jobs</h3>
              <span className="step-indicator">{jobs.length} jobs</span>
            </div>
            <dl className="definition-list">
              <div>
                <dt>Latest audit action</dt>
                <dd>{latestAuditEvent?.action ?? "No audit events"}</dd>
              </div>
              <div>
                <dt>Latest outcome</dt>
                <dd>{latestAuditEvent?.outcome ?? "n/a"}</dd>
              </div>
              <div>
                <dt>Evidence</dt>
                <dd>
                  {latestAuditEvent?.evidenceFingerprint ??
                    latestAuditEvent?.requestId ??
                    latestAuditEvent?.reasonCodes[0] ??
                    "n/a"}
                </dd>
              </div>
              <div>
                <dt>Idempotency</dt>
                <dd>{latestAuditEvent?.idempotencyKey ?? "n/a"}</dd>
              </div>
            </dl>
            <div className="table compact">
              <div className="table-row table-head">
                <span>Job</span>
                <span>Status</span>
                <span>Updated</span>
              </div>
              {jobs.map((job) => (
                <div className="table-row" key={job.id}>
                  <span>{job.name}</span>
                  <span>{job.status}</span>
                  <span>{job.updatedAt}</span>
                </div>
              ))}
            </div>
            <div className="action-row">
              <button
                className="secondary-action"
                onClick={() => onNavigate("audit-health")}
                type="button"
              >
                View audit health
              </button>
            </div>
          </section>
        </div>
      )}

      {activeOperationsView === "requests" && (
        <section className="surface">
          <div className="panel-heading">
            <h3>Provider Requests</h3>
            <span className="step-indicator">{allRequests.length} rows</span>
          </div>
          <div className="table">
            <div className="table-row table-head">
              <span>Family</span>
              <span>Type</span>
              <span>Request hash</span>
              <span>Bars</span>
              <span>Payload</span>
            </div>
            {allRequests.map((request) => (
              <div className="table-row" key={request.id}>
                <span>{request.endpointFamily}</span>
                <span>{request.requestType}</span>
                <span>{request.requestHash}</span>
                <span>{request.barCount ?? "n/a"}</span>
                <span>
                  <StatusChip
                    label={
                      request.rawPayloadStored ? "stored" : "metadata only"
                    }
                    tone={request.rawPayloadStored ? "warn" : "neutral"}
                  />
                </span>
              </div>
            ))}
          </div>
          <div className="data-list wide">
            <span>
              Environment: {allRequests[0]?.providerEnvironment ?? "paper"}
            </span>
            <span>Symbols: {allRequests[0]?.symbols.join(", ") || "n/a"}</span>
            <span>Raw provider payloads are not stored permanently</span>
          </div>
          <div className="action-row">
            <button
              className="secondary-action"
              onClick={() => onNavigate("provider-requests")}
              type="button"
            >
              View provider requests
            </button>
          </div>
        </section>
      )}

      {activeOperationsView === "settings" && (
        <div className="two-column operations-grid">
          <section className="surface">
            <div className="panel-heading">
              <h3>Settings</h3>
              <span className="step-indicator">Decision + risk</span>
            </div>
            <div className="settings-grid">
              <dl className="definition-list">
                {Object.entries(
                  settings?.decisionSettings ?? {
                    freshnessTolerance: "15 minutes",
                    reconciliationRequired: "yes",
                    paperOnly: "yes",
                  },
                ).map(([key, value]) => (
                  <div key={key}>
                    <dt>{key}</dt>
                    <dd>{value}</dd>
                  </div>
                ))}
              </dl>
              <dl className="definition-list">
                {Object.entries(
                  settings?.cacheTtls ?? {
                    marketData: "5 minutes",
                    portfolioSnapshot: "15 minutes",
                    assetValidation: "24 hours",
                  },
                ).map(([key, value]) => (
                  <div key={key}>
                    <dt>{key}</dt>
                    <dd>{value}</dd>
                  </div>
                ))}
              </dl>
            </div>
            <div className="settings-symbol-editor">
              <div className="panel-heading">
                <div>
                  <h3>Supported Strategy Symbols</h3>
                  <p className="body-copy">
                    Configured symbols are enforced for new strategies. Leave
                    the list empty to use the static fallback set.
                  </p>
                </div>
                <StatusChip
                  label={
                    configuredStrategySymbols.length > 0
                      ? `${configuredStrategySymbols.length} configured`
                      : "fallback active"
                  }
                  tone={
                    configuredStrategySymbols.length > 0 ? "good" : "neutral"
                  }
                />
              </div>
              <label className="settings-symbol-input">
                <span>Symbols</span>
                <input
                  onChange={(event) => {
                    setSupportedSymbolsInput(event.target.value);
                    setSupportedSymbolsError("");
                    setSupportedSymbolsSaved("");
                  }}
                  placeholder="TQQQ, SQQQ, UPRO"
                  value={supportedSymbolsInput}
                />
              </label>
              <div className="data-list wide">
                <span>
                  Active:{" "}
                  {activeStrategySymbols.length > 0
                    ? activeStrategySymbols.join(", ")
                    : "none"}
                </span>
                <span>
                  Fallback:{" "}
                  {fallbackStrategySymbols.length > 0
                    ? fallbackStrategySymbols.join(", ")
                    : "none"}
                </span>
              </div>
              <div className="action-row">
                <button
                  disabled={isSavingSupportedSymbols}
                  onClick={saveSupportedStrategySymbols}
                  type="button"
                >
                  {isSavingSupportedSymbols ? "Saving symbols" : "Save symbols"}
                </button>
                {supportedSymbolsSaved && (
                  <StatusChip label={supportedSymbolsSaved} tone="good" />
                )}
                {supportedSymbolsError && (
                  <StatusChip label={supportedSymbolsError} tone="danger" />
                )}
              </div>
            </div>
          </section>

          <section className="surface">
            <div className="panel-heading">
              <h3>Retention</h3>
              <span className="step-indicator">Storage policy</span>
            </div>
            <dl className="definition-list">
              <div>
                <dt>Decision runs</dt>
                <dd>{retentionPolicy?.decisionRunsDays ?? 90} days</dd>
              </div>
              <div>
                <dt>Backtest results</dt>
                <dd>{retentionPolicy?.backtestResultsDays ?? 180} days</dd>
              </div>
              <div>
                <dt>Audit events</dt>
                <dd>{retentionPolicy?.auditEventsDays ?? 365} days</dd>
              </div>
              <div>
                <dt>Raw debug payloads</dt>
                <dd>
                  {retentionPolicy?.rawDebugPayloadsEnabled
                    ? "Enabled"
                    : "Disabled"}{" "}
                  ({retentionPolicy?.rawDebugPayloadDays ?? 7} days if enabled)
                </dd>
              </div>
              <div>
                <dt>Full historical OHLCV</dt>
                <dd>
                  {retentionPolicy?.fullHistoricalOhlcvPersisted
                    ? "Persisted"
                    : "Not persisted in OLTP"}
                </dd>
              </div>
            </dl>
            <div className="action-row">
              <button type="button">Save settings</button>
              <button
                className="secondary-action"
                onClick={() => onNavigate("settings-retention")}
                type="button"
              >
                View all settings
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}

// Risk and Guardrails Screen
function RiskGuardrailsScreen({
  account,
  riskChecks,
  riskPolicy,
}: {
  account?: PlatformAccountView;
  riskChecks: RiskCheck[];
  riskPolicy: RiskPolicy | null;
}) {
  if (!account) {
    return <EmptyState label="No platform account selected." />;
  }

  const visibleRiskChecks =
    riskChecks.length > 0
      ? riskChecks
      : [
          {
            id: "risk-definition-cash",
            scope: "account",
            gate: "cash",
            status: "blocked",
            objectType: "order_preview",
            objectId: "preview",
            reasonCodes: ["INSUFFICIENT_CASH_AFTER_BUFFER"],
            evaluatedAt: "",
            platformAccountId: account.id,
          } satisfies RiskCheck,
        ];
  const blockedRiskChecks = visibleRiskChecks.filter(
    (riskCheck) => riskCheck.status !== "passed",
  );
  const riskGuardrailItems: Array<{
    id: string;
    label: string;
    description: string;
    status: WorkflowReadinessItem["status"];
    statusLabel: string;
  }> = [
    {
      id: "platform",
      label: "Platform constraints",
      description:
        "Margin, shorts, options, and live-money execution are excluded.",
      status: "complete",
      statusLabel: "enforced",
    },
    {
      id: "allocation",
      label: "Allocation limits",
      description: `Max strategy ${riskPolicy ? formatPercent(riskPolicy.maxStrategyAllocationPct) : account.riskLimits.maxStrategyAllocation}; max position ${riskPolicy ? formatPercent(riskPolicy.maxSinglePositionPct) : account.riskLimits.maxSinglePosition}; max drawdown ${riskPolicy ? formatPercent(riskPolicy.maxStrategyDrawdownPct) : "30%"}.`,
      status: "complete",
      statusLabel: "configured",
    },
    {
      id: "cash",
      label: "Cash buffer",
      description: `Minimum cash buffer is ${riskPolicy ? formatPercent(riskPolicy.cashBufferPct) : account.riskLimits.minCashBuffer}.`,
      status: "complete",
      statusLabel: "required",
    },
    {
      id: "risk-checks",
      label: "Recent checks",
      description:
        blockedRiskChecks.length > 0
          ? `${blockedRiskChecks.length} risk check${blockedRiskChecks.length === 1 ? "" : "s"} are blocking preview or execution.`
          : "All visible risk checks passed.",
      status: blockedRiskChecks.length > 0 ? "blocked" : "complete",
      statusLabel:
        blockedRiskChecks.length > 0
          ? `${blockedRiskChecks.length} blocked`
          : "clear",
    },
  ];

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Guardrail Readiness</h3>
            <p className="body-copy">
              Confirm platform constraints, account limits, cash policy, and
              latest risk checks before preview approval.
            </p>
          </div>
          <StatusChip
            label={
              blockedRiskChecks.length > 0
                ? `${blockedRiskChecks.length} blockers`
                : "ready"
            }
            tone={blockedRiskChecks.length > 0 ? "danger" : "good"}
          />
        </div>
        <CompactReadinessGrid
          className="risk-guardrail-grid"
          items={riskGuardrailItems}
        />
      </section>

      <section className="surface">
        <h3>Platform Constraints</h3>
        <div className="data-list wide">
          <span>No margin trading</span>
          <span>No short selling</span>
          <span>No options</span>
          <span>US equities and ETFs only</span>
          <span>Paper accounts only (MVP)</span>
          <span>Cash buffer required</span>
        </div>
      </section>

      <section className="surface">
        <h3>Account Risk Limits</h3>
        <dl className="definition-list">
          <div>
            <dt>Max strategy allocation</dt>
            <dd>
              {riskPolicy
                ? formatPercent(riskPolicy.maxStrategyAllocationPct)
                : account.riskLimits.maxStrategyAllocation}
            </dd>
          </div>
          <div>
            <dt>Max single position</dt>
            <dd>
              {riskPolicy
                ? formatPercent(riskPolicy.maxSinglePositionPct)
                : account.riskLimits.maxSinglePosition}
            </dd>
          </div>
          <div>
            <dt>Max strategy drawdown</dt>
            <dd>
              {riskPolicy
                ? formatPercent(riskPolicy.maxStrategyDrawdownPct)
                : "30%"}
            </dd>
          </div>
          <div>
            <dt>Minimum cash buffer</dt>
            <dd>
              {riskPolicy
                ? formatPercent(riskPolicy.cashBufferPct)
                : account.riskLimits.minCashBuffer}
            </dd>
          </div>
          <div>
            <dt>Freshness tolerance</dt>
            <dd>
              {riskPolicy
                ? `${riskPolicy.dataFreshnessToleranceMinutes} minutes`
                : "15 minutes"}
            </dd>
          </div>
          <div>
            <dt>Confidence threshold</dt>
            <dd>
              {riskPolicy ? `${riskPolicy.confidenceThreshold}/100` : "40/100"}
            </dd>
          </div>
        </dl>
      </section>

      <section className="surface">
        <h3>Recent Risk Checks</h3>
        <div className="table">
          <div className="table-row table-head">
            <span>Gate</span>
            <span>Status</span>
            <span>Object</span>
            <span>Current / limit / remaining</span>
            <span>Reason code</span>
          </div>
          {visibleRiskChecks.map((riskCheck) => (
            <div className="table-row" key={riskCheck.id}>
              <span>
                {riskCheck.scope === "aggregate"
                  ? "Aggregate"
                  : `Account ${riskCheck.connectedFinancialAccountId ?? "unknown"}`}{" "}
                · {riskCheck.gate}
              </span>
              <span>
                <StatusChip
                  label={riskCheck.status}
                  tone={riskCheck.status === "passed" ? "good" : "danger"}
                />
              </span>
              <span>
                {riskCheck.objectType}: {riskCheck.objectId}
              </span>
              <span>
                {riskCheck.currentValue == null
                  ? "n/a"
                  : `${riskCheck.currentValue}${riskCheck.unit === "percent" ? "%" : ""}`}
                {riskCheck.limitValue == null
                  ? " / n/a"
                  : ` / ${riskCheck.limitValue}${riskCheck.unit === "percent" ? "%" : ""}`}
                {riskCheck.remainingBudget == null
                  ? " / n/a"
                  : ` / ${riskCheck.remainingBudget}${riskCheck.unit === "percent" ? "%" : ""}`}
              </span>
              <span>
                {riskCheck.reasonCodes.length > 0
                  ? riskCheck.reasonCodes.join(", ")
                  : "PASS"}
              </span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

// Provider Requests Screen
function ProviderRequestsScreen({
  connectedAccounts,
  providerRequests,
}: {
  connectedAccounts: ConnectedAccount[];
  providerRequests: ProviderRequest[];
}) {
  const allRequests =
    providerRequests.length > 0
      ? providerRequests
      : connectedAccounts.flatMap((account) =>
          account.requestMetadata.map(
            (metadata) =>
              ({
                id: metadata.requestId,
                platformAccountId: account.platformAccountId,
                provider: metadata.provider,
                providerEnvironment: metadata.providerEnvironment,
                endpointFamily: "portfolio",
                requestType: metadata.endpoint,
                symbols: account.positions.map((position) => position.symbol),
                timeframe: null,
                feed: null,
                adjustment: null,
                requestHash: metadata.requestId,
                responseHash: null,
                barCount: null,
                missingDataFlags: [],
                providerRequestId: metadata.requestId,
                retrievedAt: metadata.requestedAt,
                expiresAt: metadata.requestedAt,
                error: null,
                rawPayloadStored: false,
                source: metadata.source,
              }) satisfies ProviderRequest,
          ),
        );
  const requestCount = allRequests.length;
  const requestHashCount = allRequests.filter((request) =>
    Boolean(request.requestHash),
  ).length;
  const responseHashCount = allRequests.filter((request) =>
    Boolean(request.responseHash),
  ).length;
  const missingDataRequests = allRequests.filter(
    (request) => request.missingDataFlags.length > 0,
  );
  const providerErrorRequests = allRequests.filter((request) =>
    Boolean(request.error),
  );
  const rawPayloadRequests = allRequests.filter(
    (request) => request.rawPayloadStored,
  );
  const selectedRequest = allRequests[0];
  const providerEvidenceItems: Array<{
    id: string;
    label: string;
    description: string;
    status: WorkflowReadinessItem["status"];
    statusLabel: string;
  }> = [
    {
      id: "request-hash",
      label: "Request hashes",
      description:
        requestCount > 0
          ? `${requestHashCount} of ${requestCount} requests include reproducibility hashes.`
          : "No provider request metadata is available yet.",
      status:
        requestCount > 0 && requestHashCount === requestCount
          ? "complete"
          : "pending",
      statusLabel:
        requestCount > 0 ? `${requestHashCount}/${requestCount}` : "none",
    },
    {
      id: "response-hash",
      label: "Response hashes",
      description:
        responseHashCount > 0
          ? `${responseHashCount} responses include retained response hashes.`
          : "Response hashes are not retained for the visible requests.",
      status:
        requestCount > 0 && responseHashCount === requestCount
          ? "complete"
          : "pending",
      statusLabel:
        requestCount > 0 ? `${responseHashCount}/${requestCount}` : "none",
    },
    {
      id: "missing-data",
      label: "Missing data",
      description:
        missingDataRequests.length > 0
          ? `${missingDataRequests.length} request${missingDataRequests.length === 1 ? "" : "s"} returned missing data flags.`
          : "No missing data flags are present in visible request metadata.",
      status: missingDataRequests.length > 0 ? "blocked" : "complete",
      statusLabel:
        missingDataRequests.length > 0
          ? `${missingDataRequests.length} flagged`
          : "clear",
    },
    {
      id: "provider-errors",
      label: "Provider errors",
      description:
        providerErrorRequests.length > 0
          ? `${providerErrorRequests.length} request${providerErrorRequests.length === 1 ? "" : "s"} returned provider errors.`
          : "No provider errors are visible in request metadata.",
      status: providerErrorRequests.length > 0 ? "error" : "complete",
      statusLabel:
        providerErrorRequests.length > 0
          ? `${providerErrorRequests.length} errors`
          : "clear",
    },
    {
      id: "raw-payload",
      label: "Raw payloads",
      description:
        rawPayloadRequests.length > 0
          ? `${rawPayloadRequests.length} raw payload${rawPayloadRequests.length === 1 ? "" : "s"} are stored temporarily.`
          : "Only metadata is retained for visible provider requests.",
      status: rawPayloadRequests.length > 0 ? "pending" : "complete",
      statusLabel:
        rawPayloadRequests.length > 0 ? "review retention" : "metadata only",
    },
  ];

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Provider Request Evidence</h3>
            <p className="body-copy">
              Provider request metadata is visible without exposing raw
              credentials or raw provider payloads.
            </p>
          </div>
          <StatusChip
            label={`${requestCount} request${requestCount === 1 ? "" : "s"}`}
            tone={requestCount > 0 ? "good" : "neutral"}
          />
        </div>
        <CompactReadinessGrid
          className="provider-evidence-grid"
          items={providerEvidenceItems}
        />
        <div className="table">
          <div className="table-row table-head">
            <span>Family</span>
            <span>Type</span>
            <span>Request hash</span>
            <span>Bars</span>
            <span>Payload</span>
          </div>
          {allRequests.map((r) => (
            <div className="table-row" key={r.id}>
              <span>{r.endpointFamily}</span>
              <span>{r.requestType}</span>
              <span>{r.requestHash}</span>
              <span>{r.barCount ?? "n/a"}</span>
              <span>
                <StatusChip
                  label={r.rawPayloadStored ? "stored" : "metadata only"}
                  tone={r.rawPayloadStored ? "warn" : "neutral"}
                />
              </span>
            </div>
          ))}
        </div>
        {requestCount === 0 && (
          <EmptyState label="No provider request metadata is available yet." />
        )}
      </section>

      <section className="surface">
        <h3>Request Details</h3>
        <dl className="definition-list">
          <div>
            <dt>Provider</dt>
            <dd>{selectedRequest?.provider ?? "n/a"}</dd>
          </div>
          <div>
            <dt>Environment</dt>
            <dd>{selectedRequest?.providerEnvironment ?? "n/a"}</dd>
          </div>
          <div>
            <dt>Latest request</dt>
            <dd>
              {selectedRequest?.providerRequestId ?? "No request metadata"}
            </dd>
          </div>
          <div>
            <dt>Symbols</dt>
            <dd>{selectedRequest?.symbols.join(", ") || "n/a"}</dd>
          </div>
          <div>
            <dt>Request hash</dt>
            <dd>{selectedRequest?.requestHash ?? "n/a"}</dd>
          </div>
          <div>
            <dt>Response hash</dt>
            <dd>{selectedRequest?.responseHash ?? "not retained"}</dd>
          </div>
          <div>
            <dt>Missing data flags</dt>
            <dd>
              {selectedRequest?.missingDataFlags.length
                ? selectedRequest.missingDataFlags.join(", ")
                : "none"}
            </dd>
          </div>
          <div>
            <dt>Provider error</dt>
            <dd>{selectedRequest?.error ?? "none"}</dd>
          </div>
          <div>
            <dt>Expires at</dt>
            <dd>{selectedRequest?.expiresAt ?? "n/a"}</dd>
          </div>
          <div>
            <dt>Raw payload storage</dt>
            <dd>
              {selectedRequest?.rawPayloadStored
                ? "Temporarily stored"
                : "Metadata only"}
            </dd>
          </div>
        </dl>
        <p className="body-copy">
          Raw provider payloads are not stored permanently. Request hashes and
          metadata are retained for reproducibility.
        </p>
      </section>
    </div>
  );
}

// Settings and Retention Screen
function SettingsRetentionScreen({
  account,
  retentionPolicy,
  settings,
}: {
  account?: PlatformAccountView;
  retentionPolicy: RetentionPolicy | null;
  settings: AccountSettings | null;
}) {
  if (!account) {
    return <EmptyState label="No platform account selected." />;
  }

  const decisionRunsDays = retentionPolicy?.decisionRunsDays ?? 90;
  const backtestResultsDays = retentionPolicy?.backtestResultsDays ?? 180;
  const auditEventsDays = retentionPolicy?.auditEventsDays ?? 365;
  const providerRequestMetadataDays =
    retentionPolicy?.providerRequestMetadataDays ?? 365;
  const rawDebugPayloadDays = retentionPolicy?.rawDebugPayloadDays ?? 7;
  const rawDebugPayloadsEnabled =
    retentionPolicy?.rawDebugPayloadsEnabled ?? false;
  const fullHistoricalOhlcvPersisted =
    retentionPolicy?.fullHistoricalOhlcvPersisted ?? false;
  const retentionImpactItems: Array<{
    id: string;
    label: string;
    description: string;
    status: WorkflowReadinessItem["status"];
    statusLabel: string;
  }> = [
    {
      id: "audit",
      label: "Audit evidence",
      description: `Audit events are retained for ${auditEventsDays} days for compliance and incident review.`,
      status: auditEventsDays >= 365 ? "complete" : "pending",
      statusLabel: `${auditEventsDays} days`,
    },
    {
      id: "provider-metadata",
      label: "Provider metadata",
      description: `Provider request hashes and metadata are retained for ${providerRequestMetadataDays} days.`,
      status:
        providerRequestMetadataDays >= decisionRunsDays
          ? "complete"
          : "pending",
      statusLabel: `${providerRequestMetadataDays} days`,
    },
    {
      id: "raw-payloads",
      label: "Raw debug payloads",
      description: rawDebugPayloadsEnabled
        ? `Raw debug payloads are temporarily retained for ${rawDebugPayloadDays} days.`
        : "Raw debug payload storage is disabled.",
      status: rawDebugPayloadsEnabled ? "pending" : "complete",
      statusLabel: rawDebugPayloadsEnabled
        ? `${rawDebugPayloadDays} days`
        : "disabled",
    },
    {
      id: "ohlcv",
      label: "Historical OHLCV",
      description: fullHistoricalOhlcvPersisted
        ? "Full historical OHLCV is persisted in OLTP storage."
        : "Full historical OHLCV is not persisted in OLTP storage.",
      status: fullHistoricalOhlcvPersisted ? "pending" : "complete",
      statusLabel: fullHistoricalOhlcvPersisted ? "persisted" : "not persisted",
    },
  ];

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Retention Impact</h3>
            <p className="body-copy">
              Review how long evidence, metadata, debug payloads, and market
              data artifacts remain available.
            </p>
          </div>
          <StatusChip
            label={
              rawDebugPayloadsEnabled
                ? "payload review needed"
                : "metadata first"
            }
            tone={rawDebugPayloadsEnabled ? "warn" : "good"}
          />
        </div>
        <CompactReadinessGrid
          className="retention-impact-grid"
          items={retentionImpactItems}
        />
      </section>

      <div className="two-column">
        <section className="surface">
          <h3>Decision Settings</h3>
          <dl className="definition-list">
            {Object.entries(
              settings?.decisionSettings ?? {
                freshnessTolerance: "15 minutes",
                reconciliationRequired: "yes",
                paperOnly: "yes",
              },
            ).map(([key, value]) => (
              <div key={key}>
                <dt>{key}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </section>

        <section className="surface">
          <h3>Risk Settings</h3>
          <dl className="definition-list">
            {Object.entries(
              settings?.riskSettings ?? {
                maxStrategyAllocation: account.riskLimits.maxStrategyAllocation,
                maxSinglePosition: account.riskLimits.maxSinglePosition,
                minCashBuffer: account.riskLimits.minCashBuffer,
              },
            ).map(([key, value]) => (
              <div key={key}>
                <dt>{key}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </section>
      </div>

      <section className="surface">
        <h3>Cache TTLs</h3>
        <dl className="definition-list">
          {Object.entries(
            settings?.cacheTtls ?? {
              marketData: "5 minutes",
              portfolioSnapshot: "15 minutes",
              assetValidation: "24 hours",
            },
          ).map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section className="surface">
        <h3>Retention Policy</h3>
        <dl className="definition-list">
          <div>
            <dt>Decision runs</dt>
            <dd>{decisionRunsDays} days</dd>
          </div>
          <div>
            <dt>Backtest results</dt>
            <dd>{backtestResultsDays} days</dd>
          </div>
          <div>
            <dt>Audit events</dt>
            <dd>{auditEventsDays} days</dd>
          </div>
          <div>
            <dt>Provider request metadata</dt>
            <dd>{providerRequestMetadataDays} days</dd>
          </div>
          <div>
            <dt>Raw debug payloads</dt>
            <dd>
              {rawDebugPayloadsEnabled ? "Enabled" : "Disabled"} (
              {rawDebugPayloadDays} days if enabled)
            </dd>
          </div>
          <div>
            <dt>Full historical OHLCV</dt>
            <dd>
              {fullHistoricalOhlcvPersisted
                ? "Persisted"
                : "Not persisted in OLTP"}
            </dd>
          </div>
        </dl>
        <p className="body-copy" style={{ marginTop: 12 }}>
          Full historical OHLCV data is not stored permanently in OLTP tables.
          Only request metadata, hashes, and result metrics are retained.
        </p>
      </section>

      <div className="action-row">
        <button type="button">Save settings</button>
      </div>
    </div>
  );
}
