"use client";

import { useMemo, useState, type ReactNode } from "react";
import type {
  AlpacaRequestMetadata,
  ConnectedFinancialAccountKind,
  JobStatus,
  PlatformAccount,
  PortfolioHolding,
  ProfileType,
  SingleStockDecision,
  StrategyConfidenceAssessment,
  StrategyRule,
  StrategyVersion,
} from "@stakes/contracts";

type ScreenId =
  | "admin-profile"
  | "regular-profile"
  | "account-dashboard"
  | "connected-accounts"
  | "ai-foundry"
  | "strategy-registry"
  | "backtest-lab"
  | "leaderboard"
  | "paper-deployments"
  | "audit-health";

type ScreenTemplate = {
  id: ScreenId;
  label: string;
  group: "Access" | "Portfolio" | "Research" | "Execution" | "Operations";
  api: string[];
  data: string[];
};

type UserProfile = {
  userId: string;
  email: string;
  displayName: string;
  profileType: ProfileType;
  status: "active" | "invited" | "disabled" | "archived";
  assignedPlatformAccountId?: string;
  accessibleAccountIds: string[];
  lastLoginAt: string;
};

type PlatformAccountView = PlatformAccount & {
  adminUserId: string;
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

type ConnectedAccount = {
  id: string;
  platformAccountId: string;
  provider: "Alpaca" | "Manual CSV";
  nickname: string;
  kind: ConnectedFinancialAccountKind;
  equity: number;
  cash: number;
  buyingPower: number;
  pnl: number;
  freshness: "fresh" | "stale";
  reconciliationStatus: "reconciled" | "unreconciled";
  syncStatus: "synced" | "needs_sync";
  requestMetadata: AlpacaRequestMetadata[];
  positions: Position[];
};

type Position = {
  symbol: string;
  quantity: number;
  marketValue: number;
  dayChange: string;
};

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
};

type Backtest = {
  id: string;
  platformAccountId: string;
  strategyId: string;
  strategyName: string;
  status: JobStatus;
  totalReturn: string;
  annualizedReturn: string;
  sharpe: string;
  maxDrawdown: string;
  turnover: string;
  benchmarkDelta: string;
  timeInCash: string;
  decisionCounts: string;
  barCount: number;
  inputHash: string;
  requestId: string;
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

type PaperOrderRow = {
  clientOrderId: string;
  side: "buy" | "sell";
  notional: string;
  status: "accepted" | "filled" | "partially_filled" | "rejected" | "cancelled";
  filledQuantity: string;
  averageFillPrice: string;
  approverUserId: string;
  submittedAt: string;
  reconciledAt: string | null;
};

type Deployment = {
  id: string;
  platformAccountId: string;
  strategyName: string;
  strategyVersion: string;
  connectedAccountName: string;
  allocation: string;
  status: "running" | "paused" | "ready";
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
  action:
    | "strategy.created"
    | "strategy.validation_completed"
    | "decision.evaluated"
    | "backtest.completed"
    | "confidence.changed"
    | "order_preview.created"
    | "paper_order.submitted"
    | "alpaca.request_recorded";
  objectType:
    | "strategy"
    | "validation"
    | "decision"
    | "backtest"
    | "confidence"
    | "order_preview"
    | "paper_order"
    | "alpaca_request";
  objectId: string;
  outcome: "succeeded" | "blocked" | "failed";
  reasonCodes: string[];
  requestId?: string;
  occurredAt: string;
};

type Job = {
  id: string;
  platformAccountId: string;
  name: string;
  status: JobStatus;
  updatedAt: string;
};

const screenTemplates: ScreenTemplate[] = [
  {
    id: "admin-profile",
    label: "Admin Profile",
    group: "Access",
    api: [
      "GET /me",
      "GET /me/profile",
      "GET /me/accounts",
      "POST /me/active-account",
      "GET /platform-accounts/:accountId/users",
    ],
    data: [
      "profile_type",
      "accessible_account_ids",
      "active_platform_account_id",
      "account users",
      "account settings",
    ],
  },
  {
    id: "regular-profile",
    label: "Regular User Profile",
    group: "Access",
    api: ["GET /me", "GET /me/profile", "GET /platform-accounts/:accountId"],
    data: [
      "assigned_platform_account_id",
      "allowed actions",
      "personal profile",
      "platform account summary",
    ],
  },
  {
    id: "account-dashboard",
    label: "Platform Dashboard",
    group: "Portfolio",
    api: [
      "GET /platform-accounts/:accountId",
      "GET /accounts/:platformAccountId/portfolio/current",
      "GET /accounts/:platformAccountId/connected-accounts",
      "GET /accounts/:platformAccountId/backtests",
      "GET /accounts/:platformAccountId/deployments",
      "GET /accounts/:platformAccountId/jobs",
      "GET /accounts/:platformAccountId/alerts",
    ],
    data: [
      "selected platform account",
      "total equity",
      "stock market value",
      "cash as holding",
      "latest strategies",
      "failed jobs",
      "risk and kill switch state",
    ],
  },
  {
    id: "connected-accounts",
    label: "Connected Accounts",
    group: "Portfolio",
    api: [
      "GET /accounts/:platformAccountId/connected-accounts",
      "GET /accounts/:platformAccountId/portfolio/current",
      "GET /accounts/:platformAccountId/portfolio/snapshots",
      "POST /accounts/:platformAccountId/connected-accounts/alpaca/connect",
      "POST /accounts/:platformAccountId/connected-accounts/:connectedAccountId/sync",
      "GET /accounts/:platformAccountId/connected-accounts/:connectedAccountId/positions",
      "GET /accounts/:platformAccountId/connected-accounts/:connectedAccountId/orders",
    ],
    data: [
      "provider",
      "account kind",
      "equity",
      "cash",
      "buying power",
      "positions",
      "cash holding",
      "allocation percentages",
      "reconciliation status",
      "sync freshness",
      "Alpaca request metadata",
      "raw provider payload omitted",
    ],
  },
  {
    id: "ai-foundry",
    label: "AI Strategy Foundry",
    group: "Research",
    api: [
      "POST /accounts/:platformAccountId/ai/strategy-proposals",
      "POST /accounts/:platformAccountId/ai/strategy-specs",
      "GET /accounts/:platformAccountId/ai/artifacts",
      "POST /accounts/:platformAccountId/strategies",
    ],
    data: [
      "prompt",
      "proposal",
      "strategy spec",
      "risk memo",
      "artifact lineage",
      "save/reject state",
    ],
  },
  {
    id: "strategy-registry",
    label: "Strategy Registry",
    group: "Research",
    api: [
      "GET /accounts/:platformAccountId/strategies",
      "GET /accounts/:platformAccountId/strategies/:strategyId",
      "GET /accounts/:platformAccountId/strategies/:strategyId/confidence-history",
      "GET /accounts/:platformAccountId/strategies/:strategyId/decision/current",
      "POST /accounts/:platformAccountId/alpaca/assets/validate",
      "POST /accounts/:platformAccountId/strategies",
      "POST /accounts/:platformAccountId/strategies/:strategyId/versions",
      "PATCH /accounts/:platformAccountId/strategy-versions/:versionId/state",
    ],
    data: [
      "strategy parent",
      "single-stock universe",
      "cash allocation rule",
      "entry and exit rules",
      "immutable versions",
      "lifecycle state",
      "Alpaca asset validation",
      "Alpaca request metadata",
      "tradability state",
      "current decision",
      "allocation drift",
      "risk and data gates",
      "confidence snapshot",
      "confidence history",
      "confidence limitations",
    ],
  },
  {
    id: "backtest-lab",
    label: "Backtest Lab",
    group: "Research",
    api: [
      "POST /accounts/:platformAccountId/backtests",
      "GET /accounts/:platformAccountId/backtests",
      "GET /accounts/:platformAccountId/backtests/:backtestId",
      "GET /accounts/:platformAccountId/backtests/:backtestId/trades",
      "GET /accounts/:platformAccountId/backtests/:backtestId/equity-curve",
    ],
    data: [
      "strategy version",
      "date range",
      "capital",
      "fees",
      "slippage",
      "metrics",
      "input hash",
      "Alpaca bars request metadata",
      "bar count",
      "decision counts",
      "time in cash",
      "equity curve",
      "warnings",
    ],
  },
  {
    id: "leaderboard",
    label: "Strategy Comparison",
    group: "Research",
    api: [
      "GET /accounts/:platformAccountId/strategy-comparisons",
      "GET /accounts/:platformAccountId/strategy-comparisons?sort_by=total_return_pct",
      "GET /accounts/:platformAccountId/strategy-comparisons?min_confidence_score=40",
    ],
    data: [
      "strategy version",
      "return",
      "max drawdown",
      "turnover",
      "time in cash",
      "confidence score",
      "confidence label",
      "warnings",
      "input hash",
    ],
  },
  {
    id: "paper-deployments",
    label: "Paper Deployment",
    group: "Execution",
    api: [
      "POST /accounts/:platformAccountId/strategies/:strategyId/order-preview",
      "POST /accounts/:platformAccountId/strategies/:strategyId/paper-orders",
      "GET /accounts/:platformAccountId/paper-orders",
      "GET /accounts/:platformAccountId/paper-orders/:paperOrderId",
      "POST /accounts/:platformAccountId/paper-orders/:paperOrderId/reconcile",
      "POST /accounts/:platformAccountId/deployments/paper",
      "GET /accounts/:platformAccountId/deployments",
      "POST /accounts/:platformAccountId/deployments/:deploymentId/pause",
      "POST /accounts/:platformAccountId/deployments/:deploymentId/resume",
      "POST /accounts/:platformAccountId/deployments/:deploymentId/rebalance-preview",
    ],
    data: [
      "strategy version",
      "Alpaca paper account",
      "capital allocation",
      "target holdings",
      "order preview",
      "risk gates",
      "projected cash impact",
      "rejection reasons",
      "client order ID",
      "approval evidence",
      "fill summary",
      "reconciliation status",
      "pause/resume state",
    ],
  },
  {
    id: "audit-health",
    label: "Audit & Health",
    group: "Operations",
    api: [
      "GET /accounts/:platformAccountId/audit-events",
      "GET /accounts/:platformAccountId/jobs",
      "GET /accounts/:platformAccountId/alerts",
      "GET /health",
      "POST /kill-switch/activate",
      "POST /kill-switch/deactivate",
    ],
    data: [
      "actor",
      "actor type",
      "profile type",
      "account context",
      "action type",
      "object type",
      "outcome",
      "reason codes",
      "idempotency key",
      "Alpaca request metadata",
      "raw provider payload omitted",
      "job state",
      "data freshness",
      "risk blocks",
    ],
  },
];

const platformAccounts: PlatformAccountView[] = [
  {
    id: "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
    name: "Internal Strategy Lab",
    status: "active",
    defaultCurrency: "USD",
    createdAt: "2026-01-18T14:30:00.000Z",
    adminUserId: "usr-admin",
    allowedAssetClasses: ["US equities", "ETFs", "cash"],
    featureFlags: ["AI proposals", "Backtesting", "Paper deployment"],
    riskLimits: {
      maxStrategyAllocation: "25%",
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
    adminUserId: "usr-admin",
    allowedAssetClasses: ["ETFs", "treasury ETFs", "cash"],
    featureFlags: ["AI proposals", "Backtesting"],
    riskLimits: {
      maxStrategyAllocation: "20%",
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
    email: "admin@stakes.local",
    displayName: "Admin Operator",
    profileType: "admin",
    status: "active",
    accessibleAccountIds: platformAccounts.map((account) => account.id),
    lastLoginAt: "2026-05-10T13:42:00.000Z",
  },
  regular_user: {
    userId: "usr-analyst",
    email: "analyst@stakes.local",
    displayName: "Strategy Analyst",
    profileType: "regular_user",
    status: "active",
    assignedPlatformAccountId: platformAccounts[0]?.id,
    accessibleAccountIds: [platformAccounts[0]?.id ?? ""],
    lastLoginAt: "2026-05-10T12:05:00.000Z",
  },
};

const createPortfolioRequestMetadata = (
  connectedFinancialAccountId: string,
): AlpacaRequestMetadata[] => [
  {
    provider: "ALPACA",
    providerEnvironment: "paper",
    requestId: `alpaca-account-paper-${connectedFinancialAccountId}`,
    endpoint: "/v2/account",
    requestedAt: "2026-05-13T15:20:00Z",
    rawPayloadStored: false,
  },
  {
    provider: "ALPACA",
    providerEnvironment: "paper",
    requestId: `alpaca-positions-paper-${connectedFinancialAccountId}`,
    endpoint: "/v2/positions",
    requestedAt: "2026-05-13T15:20:00Z",
    rawPayloadStored: false,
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
    lifecycle: "validated",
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
    lifecycle: "validated",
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
    lifecycle: "validated",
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
    lifecycle: "validated",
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
    totalReturn: "+18.4%",
    annualizedReturn: "+11.2%",
    sharpe: "1.18",
    maxDrawdown: "-8.7%",
    turnover: "34%",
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
    totalReturn: "+9.6%",
    annualizedReturn: "+6.7%",
    sharpe: "0.94",
    maxDrawdown: "-4.1%",
    turnover: "12%",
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
    totalReturn: "Pending",
    annualizedReturn: "Pending",
    sharpe: "Pending",
    maxDrawdown: "Pending",
    turnover: "Pending",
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
    strategyName: "SPY Cash Defense",
    strategyVersion: "v2",
    connectedAccountName: "Lab Alpaca Paper",
    allocation: "$50,000",
    status: "running",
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
        side: "buy",
        notional: "$48,200",
        status: "filled",
        filledQuantity: "78",
        averageFillPrice: "$617.95",
        approverUserId: "user-admin-operator",
        submittedAt: "2026-05-13 15:35",
        reconciledAt: "2026-05-13 15:36",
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
  },
  {
    id: "job-backtest",
    platformAccountId: platformAccounts[0]?.id ?? "",
    name: "Backtest bt-001",
    status: "completed",
    updatedAt: "2026-05-10 12:48",
  },
  {
    id: "job-strategy-validation",
    platformAccountId: platformAccounts[0]?.id ?? "",
    name: "Strategy validation AAPL v1",
    status: "completed",
    updatedAt: "2026-05-13 15:00",
  },
  {
    id: "job-etf-backtest",
    platformAccountId: platformAccounts[1]?.id ?? "",
    name: "Backtest bt-003",
    status: "running",
    updatedAt: "2026-05-10 13:39",
  },
];

const screenOrder = screenTemplates.map((screen) => screen.id);

const formatCurrency = (value: number) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(value);

const formatPercent = (value: number) =>
  `${new Intl.NumberFormat("en-US", {
    maximumFractionDigits: 1,
    minimumFractionDigits: 1,
  }).format(value)}%`;

const formatDate = (value: string) =>
  new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(new Date(value));

const getStockMarketValue = (account: ConnectedAccount) =>
  account.positions.reduce(
    (total, position) => total + position.marketValue,
    0,
  );

const getAllocationPct = (marketValue: number, totalEquity: number) => {
  if (totalEquity <= 0) {
    return 0;
  }
  return (marketValue / totalEquity) * 100;
};

const getNormalizedHoldings = (
  account: ConnectedAccount,
): PortfolioHolding[] => {
  const dataStatus: PortfolioHolding["dataStatus"] =
    account.freshness === "fresh" ? "fresh" : "stale";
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
    (assetValidation) => assetValidation.status === "validated",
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
      (validation) =>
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

const getDecisionTone = (action: SingleStockDecision["action"]) => {
  if (action === "PAUSE" || action === "SELL") {
    return "warn";
  }
  if (action === "HOLD_STOCK" || action === "HOLD_CASH") {
    return "neutral";
  }
  return "good";
};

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
  const currentCashAllocationPct = getAllocationPct(account.cash, account.equity);
  const driftPct = Number(
    (
      strategy.targetStockAllocationPct - currentStockAllocationPct
    ).toFixed(2),
  );
  const cashDriftPct = Number(
    (strategy.targetCashAllocationPct - currentCashAllocationPct).toFixed(2),
  );
  const riskReasonCodes = [
    ...(account.freshness === "fresh" ? [] : ["PORTFOLIO_DATA_NOT_FRESH"]),
    ...(account.reconciliationStatus === "reconciled"
      ? []
      : ["PORTFOLIO_UNRECONCILED"]),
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

export default function Home() {
  const [profileType, setProfileType] = useState<ProfileType>("admin");
  const [selectedAdminAccountId, setSelectedAdminAccountId] = useState(
    platformAccounts[0]?.id ?? "",
  );
  const [activeScreenId, setActiveScreenId] =
    useState<ScreenId>("account-dashboard");
  const [strategies, setStrategies] = useState<Strategy[]>(initialStrategies);

  const profile = profiles[profileType];
  const activeAccountId =
    profileType === "admin"
      ? selectedAdminAccountId
      : profile.assignedPlatformAccountId;
  const activeAccount =
    platformAccounts.find((account) => account.id === activeAccountId) ??
    platformAccounts[0];
  const accountConnectedAccounts = connectedAccounts.filter(
    (account) => account.platformAccountId === activeAccount?.id,
  );
  const accountStrategies = strategies.filter(
    (strategy) => strategy.platformAccountId === activeAccount?.id,
  );
  const accountBacktests = backtests.filter(
    (backtest) => backtest.platformAccountId === activeAccount?.id,
  );
  const accountDeployments = deployments.filter(
    (deployment) => deployment.platformAccountId === activeAccount?.id,
  );
  const accountAuditEvents = auditEvents.filter(
    (event) => event.platformAccountId === activeAccount?.id,
  );
  const accountJobs = jobs.filter(
    (job) => job.platformAccountId === activeAccount?.id,
  );
  const activeTemplate =
    screenTemplates.find((screen) => screen.id === activeScreenId) ??
    screenTemplates[0];

  const totalEquity = accountConnectedAccounts.reduce(
    (total, account) => total + account.equity,
    0,
  );
  const totalCash = accountConnectedAccounts.reduce(
    (total, account) => total + account.cash,
    0,
  );
  const totalStockMarketValue = accountConnectedAccounts.reduce(
    (total, account) => total + getStockMarketValue(account),
    0,
  );
  const latestBacktest = accountBacktests[0];
  const visibleScreens = useMemo(
    () =>
      screenTemplates.filter((screen) => {
        if (profileType === "admin") {
          return screen.id !== "regular-profile";
        }
        return screen.id !== "admin-profile";
      }),
    [profileType],
  );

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

  function createSingleStockStrategy(input: SingleStockBuilderInput) {
    const symbol = input.symbol.trim().toUpperCase();
    const strategyId = `strat-${symbol.toLowerCase()}-cash`;
    const strategyVersionId = `${strategyId}-v1`;
    const nextStrategy: Strategy = {
      strategyId,
      strategyVersionId,
      platformAccountId: activeAccount?.id ?? "",
      name: input.name.trim(),
      version: "v1",
      strategyType: "single_stock_vs_cash",
      lifecycle: "validated",
      source: input.source,
      universeSymbols: [symbol, "CASH"],
      cashBufferPct: input.cashBufferPct,
      maxStockAllocationPct: input.maxStockAllocationPct,
      targetStockAllocationPct: input.maxStockAllocationPct,
      targetCashAllocationPct: 100 - input.maxStockAllocationPct,
      entryRule: {
        ruleType: "trend_following",
        condition: "price_above_moving_average",
        movingAverageDays: input.entryMovingAverageDays,
        driftThresholdPct: null,
      },
      exitRule: {
        ruleType: "trend_following_exit",
        condition: "price_below_moving_average",
        movingAverageDays: input.exitMovingAverageDays,
        driftThresholdPct: null,
      },
      rebalanceRule: {
        ruleType: "rebalance",
        condition: "allocation_drift_exceeds_threshold",
        movingAverageDays: null,
        driftThresholdPct: input.rebalanceDriftThresholdPct,
      },
      riskRules: [
        "NO_MARGIN",
        "NO_SHORTING",
        "US_EQUITIES_AND_ETFS_ONLY",
        "CASH_BUFFER_REQUIRED",
      ],
      assetValidation: createValidatedAssetValidation(symbol),
      latestConfidence: createLatestConfidence({
        platformAccountId: activeAccount?.id ?? "",
        strategyId,
        strategyVersionId,
        source: input.source,
      }),
      versionImmutable: true,
      createdAt: "2026-05-13T15:00:00Z",
      owner: profile.displayName,
      backtests: 0,
      deployments: 0,
    };

    setStrategies((currentStrategies) => [nextStrategy, ...currentStrategies]);
  }

  function createTwoStockStrategy(input: TwoStockBuilderInput) {
    const symbols = [
      input.primarySymbol.trim().toUpperCase(),
      input.secondarySymbol.trim().toUpperCase(),
    ] as const;
    const strategyId = `strat-${symbols[0].toLowerCase()}-${symbols[1].toLowerCase()}-cash`;
    const strategyVersionId = `${strategyId}-v1`;
    const nextStrategy: Strategy = {
      strategyId,
      strategyVersionId,
      platformAccountId: activeAccount?.id ?? "",
      name: input.name.trim(),
      version: "v1",
      strategyType: "two_stock_relative_strength_vs_cash",
      lifecycle: "validated",
      source: input.source,
      universeSymbols: [symbols[0], symbols[1], "CASH"],
      cashBufferPct: input.cashBufferPct,
      targetStockAllocationsPct: [
        input.primaryStockAllocationPct,
        input.secondaryStockAllocationPct,
      ],
      targetCashAllocationPct: input.targetCashAllocationPct,
      switchRule: {
        ruleType: "relative_strength_switch",
        condition: "primary_relative_strength_above_secondary",
        movingAverageDays: null,
        lookbackDays: input.relativeStrengthLookbackDays,
        driftThresholdPct: null,
      },
      cashDefenseRule: {
        ruleType: "cash_defense",
        condition: "cash_defense_price_below_moving_average",
        movingAverageDays: input.cashDefenseMovingAverageDays,
        lookbackDays: null,
        driftThresholdPct: null,
      },
      rebalanceRule: {
        ruleType: "rebalance",
        condition: "allocation_drift_exceeds_threshold",
        movingAverageDays: null,
        lookbackDays: null,
        driftThresholdPct: input.rebalanceDriftThresholdPct,
      },
      riskRules: [
        "NO_MARGIN",
        "NO_SHORTING",
        "US_EQUITIES_AND_ETFS_ONLY",
        "MAX_TWO_STOCKS_PLUS_CASH",
        "CASH_BUFFER_REQUIRED",
      ],
      assetValidations: [
        createValidatedAssetValidation(symbols[0]),
        createValidatedAssetValidation(symbols[1]),
      ],
      latestConfidence: createLatestConfidence({
        platformAccountId: activeAccount?.id ?? "",
        strategyId,
        strategyVersionId,
        source: input.source,
      }),
      versionImmutable: true,
      createdAt: "2026-05-13T15:00:00Z",
      owner: profile.displayName,
      backtests: 0,
      deployments: 0,
    };

    setStrategies((currentStrategies) => [nextStrategy, ...currentStrategies]);
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-block">
          <div className="brand">Stakes</div>
          <div className="brand-subtitle">Internal strategy operations</div>
        </div>
        <div className="topbar-controls" aria-label="Workspace context">
          <div className="segmented-control" aria-label="Profile type">
            <button
              className={profileType === "admin" ? "is-active" : ""}
              onClick={() => changeProfile("admin")}
              type="button"
            >
              Admin
            </button>
            <button
              className={profileType === "regular_user" ? "is-active" : ""}
              onClick={() => changeProfile("regular_user")}
              type="button"
            >
              Regular
            </button>
          </div>
          <label className="account-select">
            <span>Platform Account</span>
            <select
              disabled={profileType === "regular_user"}
              onChange={(event) =>
                setSelectedAdminAccountId(event.target.value)
              }
              value={activeAccount?.id}
            >
              {platformAccounts
                .filter((account) =>
                  profile.accessibleAccountIds.includes(account.id),
                )
                .map((account) => (
                  <option key={account.id} value={account.id}>
                    {account.name}
                  </option>
                ))}
            </select>
          </label>
        </div>
      </header>

      <div className="workspace">
        <aside className="sidebar" aria-label="MVP templates">
          <div className="sidebar-section">
            <div className="eyebrow">Required Templates</div>
            <div className="deferred-row">
              <span>Login</span>
              <span className="status-chip muted">deferred</span>
            </div>
          </div>
          <nav className="nav-list">
            {visibleScreens.map((screen) => (
              <button
                className={
                  screen.id === activeScreenId
                    ? "nav-item is-active"
                    : "nav-item"
                }
                key={screen.id}
                onClick={() => setActiveScreenId(screen.id)}
                type="button"
              >
                <span>{screen.label}</span>
                <span>{screen.group}</span>
              </button>
            ))}
          </nav>
        </aside>

        <main className="main">
          <section className="context-band" aria-label="Active context">
            <div>
              <div className="eyebrow">Active Account Context</div>
              <h1>{activeAccount?.name}</h1>
            </div>
            <div className="context-metrics">
              <Metric label="Profile" value={profile.profileType} />
              <Metric
                label="Account status"
                value={activeAccount?.status ?? "unknown"}
              />
              <Metric
                label="Kill switch"
                value={activeAccount?.killSwitch ?? "unknown"}
              />
            </div>
          </section>

          <section className="screen-layout">
            <div className="screen-content">
              <div className="screen-header">
                <div>
                  <div className="eyebrow">{activeTemplate?.group}</div>
                  <h2>{activeTemplate?.label}</h2>
                </div>
                <div className="step-indicator">
                  {screenOrder.indexOf(activeScreenId) + 1} /{" "}
                  {screenOrder.length}
                </div>
              </div>

              {activeScreenId === "admin-profile" && (
                <AdminProfileScreen
                  account={activeAccount}
                  profile={profile}
                  userProfiles={Object.values(profiles)}
                />
              )}
              {activeScreenId === "regular-profile" && (
                <RegularProfileScreen
                  account={activeAccount}
                  profile={profile}
                />
              )}
              {activeScreenId === "account-dashboard" && (
                <AccountDashboardScreen
                  account={activeAccount}
                  backtest={latestBacktest}
                  connectedAccounts={accountConnectedAccounts}
                  deployments={accountDeployments}
                  jobs={accountJobs}
                  strategies={accountStrategies}
                  totalCash={totalCash}
                  totalEquity={totalEquity}
                  totalStockMarketValue={totalStockMarketValue}
                />
              )}
              {activeScreenId === "connected-accounts" && (
                <ConnectedAccountsScreen accounts={accountConnectedAccounts} />
              )}
              {activeScreenId === "ai-foundry" && (
                <AiFoundryScreen account={activeAccount} profile={profile} />
              )}
              {activeScreenId === "strategy-registry" && (
                <StrategyRegistryScreen
                  connectedAccount={accountConnectedAccounts[0]}
                  onCreateSingleStockStrategy={createSingleStockStrategy}
                  onCreateTwoStockStrategy={createTwoStockStrategy}
                  strategies={accountStrategies}
                />
              )}
              {activeScreenId === "backtest-lab" && (
                <BacktestLabScreen
                  backtests={accountBacktests}
                  strategies={accountStrategies}
                />
              )}
              {activeScreenId === "leaderboard" && (
                <LeaderboardScreen
                  backtests={accountBacktests}
                  strategies={accountStrategies}
                />
              )}
              {activeScreenId === "paper-deployments" && (
                <PaperDeploymentsScreen deployments={accountDeployments} />
              )}
              {activeScreenId === "audit-health" && (
                <AuditHealthScreen
                  account={activeAccount}
                  auditEvents={accountAuditEvents}
                  jobs={accountJobs}
                />
              )}
            </div>

            <aside className="api-panel" aria-label="API requirements">
              <div className="panel-heading">
                <div className="eyebrow">Service Needs</div>
                <h3>{activeTemplate?.label}</h3>
              </div>
              <div className="api-list">
                {activeTemplate?.api.map((endpoint) => (
                  <code key={endpoint}>{endpoint}</code>
                ))}
              </div>
              <div className="data-list">
                {activeTemplate?.data.map((field) => (
                  <span key={field}>{field}</span>
                ))}
              </div>
            </aside>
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
          value={String(profile.accessibleAccountIds.length)}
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
            .filter((user) => user.accessibleAccountIds.includes(account.id))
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
          <span>View account dashboard</span>
          <span>Create AI strategy proposals</span>
          <span>Run backtests</span>
          <span>View account strategies</span>
          <span>No account switching</span>
          <span>No user management</span>
        </div>
      </section>
    </div>
  );
}

function AccountDashboardScreen({
  account,
  backtest,
  connectedAccounts,
  deployments,
  jobs,
  strategies,
  totalCash,
  totalEquity,
  totalStockMarketValue,
}: {
  account?: PlatformAccountView;
  backtest?: Backtest;
  connectedAccounts: ConnectedAccount[];
  deployments: Deployment[];
  jobs: Job[];
  strategies: Strategy[];
  totalCash: number;
  totalEquity: number;
  totalStockMarketValue: number;
}) {
  if (!account) {
    return <EmptyState label="No platform account selected." />;
  }

  const failedJobs = jobs.filter((job) => job.status === "failed").length;

  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="Total equity" value={formatCurrency(totalEquity)} />
        <Metric
          label="Stock market value"
          value={formatCurrency(totalStockMarketValue)}
        />
        <Metric label="Cash balance" value={formatCurrency(totalCash)} />
        <Metric
          label="Cash allocation"
          value={formatPercent(getAllocationPct(totalCash, totalEquity))}
        />
      </div>
      <div className="two-column">
        <section className="surface">
          <h3>Latest Work</h3>
          <dl className="definition-list">
            <div>
              <dt>Latest backtest</dt>
              <dd>{backtest?.strategyName ?? "None"}</dd>
            </div>
            <div>
              <dt>Backtest status</dt>
              <dd>{backtest?.status ?? "No jobs"}</dd>
            </div>
            <div>
              <dt>Strategies</dt>
              <dd>{strategies.length}</dd>
            </div>
            <div>
              <dt>Failed jobs</dt>
              <dd>{failedJobs}</dd>
            </div>
            <div>
              <dt>Connected accounts</dt>
              <dd>{connectedAccounts.length}</dd>
            </div>
            <div>
              <dt>Active deployments</dt>
              <dd>{deployments.length}</dd>
            </div>
          </dl>
        </section>
        <section className="surface">
          <h3>Governance</h3>
          <dl className="definition-list">
            <div>
              <dt>Kill switch</dt>
              <dd>{account.killSwitch}</dd>
            </div>
            <div>
              <dt>Max strategy allocation</dt>
              <dd>{account.riskLimits.maxStrategyAllocation}</dd>
            </div>
            <div>
              <dt>Max single position</dt>
              <dd>{account.riskLimits.maxSinglePosition}</dd>
            </div>
            <div>
              <dt>Minimum cash buffer</dt>
              <dd>{account.riskLimits.minCashBuffer}</dd>
            </div>
          </dl>
        </section>
      </div>
    </div>
  );
}

function ConnectedAccountsScreen({
  accounts,
}: {
  accounts: ConnectedAccount[];
}) {
  const totalEquity = accounts.reduce(
    (total, account) => total + account.equity,
    0,
  );
  const totalCash = accounts.reduce(
    (total, account) => total + account.cash,
    0,
  );
  const totalStockMarketValue = accounts.reduce(
    (total, account) => total + getStockMarketValue(account),
    0,
  );
  const normalizedHoldings = accounts.flatMap((account) =>
    getNormalizedHoldings(account).map((holding) => ({
      ...holding,
      accountName: account.nickname,
      reconciliationStatus: account.reconciliationStatus,
    })),
  );

  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="Total equity" value={formatCurrency(totalEquity)} />
        <Metric
          label="Stock market value"
          value={formatCurrency(totalStockMarketValue)}
        />
        <Metric label="Cash balance" value={formatCurrency(totalCash)} />
        <Metric
          label="Cash allocation"
          value={formatPercent(getAllocationPct(totalCash, totalEquity))}
        />
      </div>
      <section className="surface">
        <h3>Connected Financial Accounts</h3>
        <div className="table account-table">
          <div className="table-row table-head">
            <span>Name</span>
            <span>Kind</span>
            <span>Equity</span>
            <span>Cash</span>
            <span>Latest request</span>
            <span>State</span>
          </div>
          {accounts.map((account) => (
            <div className="table-row" key={account.id}>
              <span>{account.nickname}</span>
              <span>{account.kind}</span>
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
        <div className="table positions">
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
    </div>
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
          Build a daily-bar ETF strategy that reduces exposure when volatility
          rises, keeps at least 5% cash, and explains the risk controls.
        </div>
        <div className="action-row">
          <button type="button">Generate proposal</button>
          <button type="button">Save draft</button>
          <button type="button">Reject</button>
        </div>
      </section>
      <div className="two-column">
        <section className="surface">
          <h3>Generated Proposal</h3>
          <p className="body-copy">
            AI artifact linked to {account?.name ?? "selected account"} by{" "}
            {profile.displayName}. The strategy candidate is labeled
            AI-generated until validation and deterministic backtesting pass.
          </p>
        </section>
        <section className="surface">
          <h3>Risk Memo</h3>
          <dl className="definition-list">
            <div>
              <dt>Primary risk</dt>
              <dd>Lagging volatility signal during fast market reversals</dd>
            </div>
            <div>
              <dt>Required validation</dt>
              <dd>Universe coverage, turnover threshold, max drawdown check</dd>
            </div>
          </dl>
        </section>
      </div>
    </div>
  );
}

function StrategyRegistryScreen({
  connectedAccount,
  onCreateSingleStockStrategy,
  onCreateTwoStockStrategy,
  strategies,
}: {
  connectedAccount?: ConnectedAccount;
  onCreateSingleStockStrategy: (input: SingleStockBuilderInput) => void;
  onCreateTwoStockStrategy: (input: TwoStockBuilderInput) => void;
  strategies: Strategy[];
}) {
  const [singleBuilder, setSingleBuilder] = useState({
    name: "AAPL vs Cash Momentum",
    symbol: "AAPL",
    source: "AI_GENERATED" as Strategy["source"],
    cashBufferPct: "5",
    maxStockAllocationPct: "95",
    entryMovingAverageDays: "50",
    exitMovingAverageDays: "50",
    rebalanceDriftThresholdPct: "5",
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
  });
  const [singleBuilderError, setSingleBuilderError] = useState("");
  const [twoBuilderError, setTwoBuilderError] = useState("");
  const selectedStrategy = strategies[0];
  const selectedDecision = selectedStrategy
    ? buildSingleStockDecisionSummary(selectedStrategy, connectedAccount)
    : undefined;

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
    });
  }

  return (
    <div className="stack">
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
            <span>Stock symbol</span>
            <input
              onChange={(event) =>
                updateSingleBuilder("symbol", event.target.value)
              }
              value={singleBuilder.symbol}
            />
          </label>
          <label>
            <span>Source</span>
            <select
              onChange={(event) =>
                updateSingleBuilder("source", event.target.value)
              }
              value={singleBuilder.source}
            >
              <option value="AI_GENERATED">AI generated</option>
              <option value="MANUAL">Manual</option>
            </select>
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
                updateSingleBuilder("entryMovingAverageDays", event.target.value)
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
            <StatusChip label={singleBuilderError} tone="warn" />
          )}
        </div>
      </section>

      <section className="surface">
        <h3>Two-Stock Strategy Builder</h3>
        <div className="form-grid strategy-builder-grid">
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
            <span>Source</span>
            <select
              onChange={(event) =>
                updateTwoBuilder("source", event.target.value)
              }
              value={twoBuilder.source}
            >
              <option value="AI_GENERATED">AI generated</option>
              <option value="MANUAL">Manual</option>
            </select>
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
                updateTwoBuilder("primaryStockAllocationPct", event.target.value)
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
            <StatusChip label={twoBuilderError} tone="warn" />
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
          </div>
          {strategies.map((strategy) => (
            <div className="table-row" key={strategy.strategyVersionId}>
              <span>{strategy.name}</span>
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
            </div>
          ))}
        </div>
      </section>

      {selectedStrategy && (
        <section className="surface">
          <h3>Version Definition</h3>
          <dl className="definition-list">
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
                  (limitation) => (
                    <StatusChip key={limitation} label={limitation} />
                  ),
                )}
              </dd>
            </div>
          </dl>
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
  backtests,
  strategies,
}: {
  backtests: Backtest[];
  strategies: Strategy[];
}) {
  return (
    <div className="stack">
      <section className="surface">
        <h3>Backtest Configuration</h3>
        <div className="form-grid">
          <label>
            <span>Strategy version</span>
            <select>
              {strategies.map((strategy) => (
                <option key={strategy.strategyVersionId}>
                  {strategy.name} {strategy.version}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span>Initial capital</span>
            <input readOnly value="$100,000" />
          </label>
          <label>
            <span>Date range</span>
            <input readOnly value="2021-01-01 to 2025-12-31" />
          </label>
          <label>
            <span>Benchmark</span>
            <input readOnly value="SPY" />
          </label>
        </div>
      </section>
      <section className="surface">
        <h3>Recent Results</h3>
        <div className="table">
          <div className="table-row table-head">
            <span>Run</span>
            <span>Status</span>
            <span>Total return</span>
            <span>Drawdown</span>
            <span>Turnover</span>
            <span>Cash time</span>
            <span>Warning</span>
          </div>
          {backtests.map((backtest) => (
            <div className="table-row" key={backtest.id}>
              <span>{backtest.strategyName}</span>
              <span>{backtest.status}</span>
              <span>{backtest.totalReturn}</span>
              <span>{backtest.maxDrawdown}</span>
              <span>{backtest.turnover}</span>
              <span>{backtest.timeInCash}</span>
              <span>{backtest.warning}</span>
            </div>
          ))}
        </div>
      </section>
      <section className="surface">
        <h3>Alpaca Backtest Evidence</h3>
        <div className="table">
          <div className="table-row table-head">
            <span>Run</span>
            <span>Request</span>
            <span>Input hash</span>
            <span>Bars</span>
            <span>Decisions</span>
          </div>
          {backtests.map((backtest) => (
            <div className="table-row" key={`${backtest.id}-evidence`}>
              <span>{backtest.id}</span>
              <span>{backtest.requestId}</span>
              <span>{backtest.inputHash}</span>
              <span>{backtest.barCount}</span>
              <span>{backtest.decisionCounts}</span>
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
          <span>Raw Alpaca bars not stored</span>
        </div>
      </section>
    </div>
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
  strategies,
}: {
  backtests: Backtest[];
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
      .filter(
        (comparison) => comparison.confidenceScore >= minConfidenceScore,
      )
      .sort(
        (left, right) =>
          comparisonMetric(right, sortBy) - comparisonMetric(left, sortBy),
      );

    return ranked.map((comparison, index) => ({
      ...comparison,
      rank: index + 1,
    }));
  }, [backtests, minConfidenceScore, sortBy, statusFilter, strategies]);

  return (
    <div className="stack">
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

function PaperDeploymentsScreen({
  deployments,
}: {
  deployments: Deployment[];
}) {
  if (deployments.length === 0) {
    return <EmptyState label="No paper deployments for this account." />;
  }

  return (
    <div className="stack">
      <section className="surface">
        <h3>Paper Deployment Runs</h3>
        <div className="table">
          <div className="table-row table-head">
            <span>Strategy</span>
            <span>Account</span>
            <span>Allocation</span>
            <span>Status</span>
            <span>Drift</span>
            <span>Next run</span>
          </div>
          {deployments.map((deployment) => (
            <div className="table-row" key={deployment.id}>
              <span>
                {deployment.strategyName} {deployment.strategyVersion}
              </span>
              <span>{deployment.connectedAccountName}</span>
              <span>{deployment.allocation}</span>
              <span>{deployment.status}</span>
              <span>{deployment.drift}</span>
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
        {deployments.every((deployment) => deployment.paperOrders.length === 0) ? (
          <EmptyState label="No paper orders submitted yet." />
        ) : (
          <div className="table paper-orders-table">
            <div className="table-row table-head">
              <span>Client order ID</span>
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
                  <span>{order.side}</span>
                  <span>{order.notional}</span>
                  <span>
                    <StatusChip
                      label={order.status}
                      tone={
                        order.status === "filled"
                          ? "good"
                          : order.status === "rejected" ||
                              order.status === "cancelled"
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
  return (
    <div className="stack">
      <div className="summary-grid">
        <Metric label="Audit events" value={String(auditEvents.length)} />
        <Metric label="Jobs" value={String(jobs.length)} />
        <Metric label="Kill switch" value={account?.killSwitch ?? "unknown"} />
      </div>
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
                  tone={event.outcome === "succeeded" ? "good" : "warn"}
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
}: {
  label: string;
  tone?: "neutral" | "good" | "warn";
}) {
  return <span className={`status-chip ${tone}`}>{label}</span>;
}
