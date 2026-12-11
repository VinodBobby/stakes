import { z } from "zod";
import contractVersion from "./api-contract-version.json" with { type: "json" };

/**
 * Version the wire contracts independently from service releases. A service
 * may add a compatible field without changing this value; incompatible shape
 * changes require a new version and a rolling-deployment plan.
 */
export const API_CONTRACT_VERSION = contractVersion.version as 2;
export const WORKER_JOB_SCHEMA_VERSION = 1 as const;

export const ErrorCategorySchema = z.enum([
  "auth",
  "tenancy",
  "validation",
  "provider",
  "queue",
  "persistence",
  "safety",
  "contract",
  "configuration",
  "internal",
]);
export type ErrorCategory = z.infer<typeof ErrorCategorySchema>;

export const ErrorEnvelopeSchema = z.object({
  code: z.string().min(1),
  category: ErrorCategorySchema,
  message: z.string().min(1),
  retryable: z.boolean(),
  details: z.record(z.string(), z.unknown()).default({}),
}).strict();
export type ErrorEnvelope = z.infer<typeof ErrorEnvelopeSchema>;

export const ProfileTypeSchema = z.enum(["admin", "regular_user"]);
export type ProfileType = z.infer<typeof ProfileTypeSchema>;

export const PlatformAccountStatusSchema = z.enum([
  "active",
  "suspended",
  "archived",
  "disabled",
]);
export type PlatformAccountStatus = z.infer<typeof PlatformAccountStatusSchema>;

export const ConnectedFinancialAccountKindSchema = z.enum([
  "paper",
  "live_read_only",
  "live_executable",
]);
export type ConnectedFinancialAccountKind = z.infer<
  typeof ConnectedFinancialAccountKindSchema
>;

export const PortfolioHoldingSchema = z.object({
  holdingType: z.enum(["stock", "cash"]),
  symbol: z.string().min(1),
  quantity: z.number().nullable(),
  marketValue: z.number().nonnegative(),
  allocationPct: z.number().min(0).max(100),
  averageEntryPrice: z.number().nonnegative().nullable(),
  dataStatus: z.enum(["fresh", "stale", "incomplete", "missing"]),
}).strict();
export type PortfolioHolding = z.infer<typeof PortfolioHoldingSchema>;

export const PortfolioOrderFillSchema = z.object({
  filledQuantity: z.number().nonnegative(),
  averageFillPrice: z.number().nonnegative().nullable(),
  filledAt: z.string().datetime().nullable(),
}).strict();
export type PortfolioOrderFill = z.infer<typeof PortfolioOrderFillSchema>;

export const PortfolioOrderSchema = z.object({
  providerOrderId: z.string().min(1),
  clientOrderId: z.string().min(1).nullable(),
  symbol: z.string().min(1),
  side: z.enum(["buy", "sell"]),
  notional: z.number().nonnegative(),
  quantity: z.number().nonnegative().nullable(),
  status: z.enum([
    "accepted",
    "filled",
    "partially_filled",
    "rejected",
    "cancelled",
  ]),
  providerStatus: z.string().nullable().optional(),
  filled: PortfolioOrderFillSchema,
  submittedAt: z.string().datetime(),
  dataStatus: z.enum(["fresh", "stale", "incomplete", "missing"]).default("fresh"),
}).strict();
export type PortfolioOrder = z.infer<typeof PortfolioOrderSchema>;

export const PortfolioPerformanceSchema = z.object({
  dayChange: z.number().nullable(),
  dayChangePct: z.number().nullable(),
  dayPeriod: z.string().nullable(),
  daySource: z.enum(["provider_account", "unavailable"]),
  periodChange: z.number().nullable(),
  periodChangePct: z.number().nullable(),
  periodStart: z.string().datetime().nullable(),
  periodEnd: z.string().datetime().nullable(),
  periodSource: z.enum(["snapshot_history", "unavailable"]),
  cashFlows: z.number().nullable().default(null),
  fees: z.number().nullable().default(null),
  otherAdjustments: z.number().nullable().default(null),
}).strict();
export type PortfolioPerformance = z.infer<typeof PortfolioPerformanceSchema>;

export const ProviderTransactionEvidenceSchema = z.object({
  sourceId: z.string().min(1),
  evidenceType: z.enum(["fill", "fee", "cash_flow", "other_adjustment"]),
  providerActivityType: z.string().min(1),
  connectedFinancialAccountId: z.string().min(1),
  sourceTimestamp: z.string().datetime(),
  providerCreatedAt: z.string().datetime().nullable().default(null),
  evaluatedPeriodStart: z.string().datetime().nullable().default(null),
  evaluatedPeriodEnd: z.string().datetime().nullable().default(null),
  dataStatus: z.enum(["fresh", "stale", "incomplete", "missing"]).default("fresh"),
  symbol: z.string().nullable().default(null),
  side: z.enum(["buy", "sell"]).nullable().default(null),
  quantity: z.number().nonnegative().nullable().default(null),
  unitPrice: z.number().nonnegative().nullable().default(null),
  amount: z.number().nullable().default(null),
  orderId: z.string().nullable().default(null),
  limitations: z.array(z.string()).default([]),
}).strict();
export type ProviderTransactionEvidence = z.infer<
  typeof ProviderTransactionEvidenceSchema
>;

export const ProviderRequestMetadataSchema = z.object({
  provider: z.enum(["ALPACA", "SCHWAB", "ROBINHOOD", "POLYMARKET"]),
  providerEnvironment: z.enum(["paper", "live", "real"]),
  requestId: z.string().min(1),
  endpoint: z.string().min(1),
  requestedAt: z.string().datetime(),
  rawPayloadStored: z.literal(false),
  source: z.enum(["provider", "static_fixture"]).default("provider"),
  feed: z.string().nullable().optional(),
}).strict();
export type ProviderRequestMetadata = z.infer<
  typeof ProviderRequestMetadataSchema
>;

export const AlpacaRequestMetadataSchema = ProviderRequestMetadataSchema.extend({
  provider: z.literal("ALPACA"),
  providerEnvironment: z.enum(["paper", "real"]),
});
export type AlpacaRequestMetadata = z.infer<
  typeof AlpacaRequestMetadataSchema
>;

export const PriceHistoryBarSchema = z.object({
  symbol: z.string().min(1),
  timestamp: z.string().datetime(),
  open: z.number().positive(),
  high: z.number().positive(),
  low: z.number().positive(),
  close: z.number().positive(),
}).strict();
export type PriceHistoryBar = z.infer<typeof PriceHistoryBarSchema>;

export const PriceHistorySchema = z.object({
  platformAccountId: z.string().min(1),
  symbol: z.string().min(1),
  startDate: z.string().date(),
  endDate: z.string().date(),
  timeframe: z.enum(["1Day", "1Hour"]),
  adjustment: z.enum(["raw", "split", "dividend", "all"]),
  dataStatus: z.enum(["fresh", "stale", "incomplete", "missing"]),
  bars: z.array(PriceHistoryBarSchema),
  requestMetadata: AlpacaRequestMetadataSchema,
  warnings: z.array(z.string()),
});
export type PriceHistory = z.infer<typeof PriceHistorySchema>;

export const PortfolioSnapshotSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  connectedFinancialAccountId: z.string().min(1),
  provider: z.enum([
    "Alpaca",
    "Manual CSV",
    "Charles Schwab",
    "Robinhood Crypto",
  ]),
  providerEnvironment: z.enum(["paper", "live_read_only", "manual"]),
  currency: z.string().length(3),
  totalEquity: z.number().nonnegative(),
  stockMarketValue: z.number().nonnegative(),
  cashBalance: z.number().nonnegative(),
  cashAllocationPct: z.number().min(0).max(100),
  holdings: z.array(PortfolioHoldingSchema),
  freshnessStatus: z.enum(["fresh", "stale", "incomplete", "missing"]),
  reconciliationStatus: z.enum(["reconciled", "unreconciled"]),
  asOf: z.string().datetime(),
  providerObservationId: z.string().min(1).nullable().default(null),
  syncStartedAt: z.string().datetime().nullable().default(null),
  performance: PortfolioPerformanceSchema,
  source: z.enum([
    "alpaca_account_sync",
    "schwab_account_sync",
    "robinhood_account_sync",
    "manual_import",
  ]),
  requestMetadata: z.array(ProviderRequestMetadataSchema),
  warnings: z.array(z.string()),
  providerAccountId: z.string().nullable().default(null),
  buyingPower: z.number().nonnegative().default(0),
  brokerCapabilities: z.array(z.string()).default([]),
  orders: z.array(PortfolioOrderSchema).default([]),
  syncStatus: z.enum(["succeeded", "partial", "failed"]).default("succeeded"),
  lastSuccessfulRefreshAt: z.string().datetime().nullable().default(null),
  syncErrors: z.array(z.string()).default([]),
  transactionEvidenceStatus: z
    .enum(["complete", "partial", "unavailable"])
    .default("unavailable"),
  transactionEvidence: z.array(ProviderTransactionEvidenceSchema).default([]),
  transactionEvidenceLimitations: z.array(z.string()).default([]),
  transactionEvidenceWatermark: z.string().datetime().nullable().default(null),
}).strict();
export type PortfolioSnapshot = z.infer<typeof PortfolioSnapshotSchema>;

export const PortfolioSnapshotHistoryPageSchema = z.object({
  items: z.array(PortfolioSnapshotSchema),
  nextCursor: z.string().min(1).nullable(),
  hasMore: z.boolean(),
});
export type PortfolioSnapshotHistoryPage = z.infer<
  typeof PortfolioSnapshotHistoryPageSchema
>;

export const ConnectedAccountSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: z.enum([
    "Alpaca",
    "Manual CSV",
    "Charles Schwab",
    "Robinhood Crypto",
  ]),
  nickname: z.string().min(1),
  kind: z.enum(["paper", "live_read_only", "live_executable"]),
  status: z.enum(["active", "inactive"]).default("active"),
  equity: z.number().nonnegative(),
  cash: z.number().nonnegative(),
  buyingPower: z.number().nonnegative(),
  freshness: z.enum(["fresh", "stale", "incomplete", "missing"]),
  reconciliationStatus: z.enum(["reconciled", "unreconciled"]),
  syncStatus: z.enum(["synced", "needs_sync"]),
  requestMetadata: z.array(ProviderRequestMetadataSchema),
  providerAccountId: z.string().nullable().default(null),
  capabilities: z.array(z.string()).default([]),
  lastAttemptedRefreshAt: z.string().datetime().nullable().default(null),
  lastSuccessfulRefreshAt: z.string().datetime().nullable().default(null),
  syncError: z.string().nullable().default(null),
});
export type ConnectedAccount = z.infer<typeof ConnectedAccountSchema>;

export const CreateSingleStockStrategyRequestSchema = z.object({
  name: z.string().min(1).max(120),
  symbol: z.string().min(1).max(10),
  aiGenerated: z.boolean().default(false),
  cashBufferPct: z.number().min(0).max(100),
  maxStockAllocationPct: z.number().gt(0).max(100),
  entryMovingAverageDays: z.number().int().min(2).max(300).default(50),
  exitMovingAverageDays: z.number().int().min(2).max(300).default(50),
  rebalanceDriftThresholdPct: z.number().gt(0).max(50).default(5),
  thesis: z.string().min(1).max(2000).default("Strategy thesis pending."),
  cadence: z.enum(["long_term", "daily", "weekly"]).default("long_term"),
  reviewDate: z.string().max(32).nullable().optional(),
  targetUnit: z.enum(["price", "portfolio_value"]).default("price"),
  targetValue: z.number().nonnegative().nullable().optional(),
  targetRangeMin: z.number().nonnegative().nullable().optional(),
  targetRangeMax: z.number().nonnegative().nullable().optional(),
  sentimentTriggers: z.array(z.string()).max(12).default([]),
  conditionTriggers: z.array(z.string()).max(12).default([]),
  positionSizePct: z.number().gt(0).max(100).nullable().optional(),
  exitPlan: z.array(z.string()).max(12).default([]),
  ownerUserId: z.string().min(1).max(160).nullable().optional(),
});
export type CreateSingleStockStrategyRequest = z.infer<
  typeof CreateSingleStockStrategyRequestSchema
>;

export const CreateTwoStockStrategyRequestSchema = z
  .object({
    name: z.string().min(1).max(120),
    symbols: z.tuple([z.string().min(1).max(10), z.string().min(1).max(10)]),
    aiGenerated: z.boolean().default(false),
    cashBufferPct: z.number().min(0).max(100),
    targetStockAllocationsPct: z.tuple([
      z.number().gt(0).max(100),
      z.number().gt(0).max(100),
    ]),
    targetCashAllocationPct: z.number().min(0).max(100),
    relativeStrengthLookbackDays: z.number().int().min(2).max(300).default(63),
    cashDefenseMovingAverageDays: z.number().int().min(2).max(300).default(100),
    rebalanceDriftThresholdPct: z.number().gt(0).max(50).default(5),
    thesis: z.string().min(1).max(2000).default("Strategy thesis pending."),
    cadence: z.enum(["long_term", "daily", "weekly"]).default("long_term"),
    reviewDate: z.string().max(32).nullable().optional(),
    targetUnit: z.enum(["price", "portfolio_value"]).default("price"),
    targetValue: z.number().nonnegative().nullable().optional(),
    targetRangeMin: z.number().nonnegative().nullable().optional(),
    targetRangeMax: z.number().nonnegative().nullable().optional(),
    sentimentTriggers: z.array(z.string()).max(12).default([]),
    conditionTriggers: z.array(z.string()).max(12).default([]),
    exitPlan: z.array(z.string()).max(12).default([]),
    ownerUserId: z.string().min(1).max(160).nullable().optional(),
  })
  .refine(
    (request) => {
      const allocationTotal =
        request.targetStockAllocationsPct[0] +
        request.targetStockAllocationsPct[1] +
        request.targetCashAllocationPct;
      return Math.abs(allocationTotal - 100) < 0.000001;
    },
    "Target stock and cash allocations must sum to 100",
  )
  .refine(
    (request) => request.targetCashAllocationPct >= request.cashBufferPct,
    "Target cash allocation must satisfy the cash buffer",
  );
export type CreateTwoStockStrategyRequest = z.infer<
  typeof CreateTwoStockStrategyRequestSchema
>;

export const CreateStrategyRequestSchema = z.union([
  CreateSingleStockStrategyRequestSchema,
  CreateTwoStockStrategyRequestSchema,
]);
export type CreateStrategyRequest = z.infer<typeof CreateStrategyRequestSchema>;

export const AssetValidationSchema = z.object({
  provider: z.literal("ALPACA"),
  providerAssetId: z.string().min(1).nullable(),
  symbol: z.string().min(1),
  name: z.string().min(1).nullable(),
  assetClass: z.literal("us_equity"),
  exchange: z.string().min(1).nullable(),
  status: z.enum(["validated", "unsupported"]),
  active: z.boolean(),
  tradable: z.boolean(),
  fractionalTradable: z.boolean(),
  marginable: z.boolean(),
  shortable: z.boolean(),
  easyToBorrow: z.boolean(),
  validatedAt: z.string().datetime(),
  requestMetadata: AlpacaRequestMetadataSchema,
  warnings: z.array(z.string()),
});
export type AssetValidation = z.infer<typeof AssetValidationSchema>;

export const ValidateAlpacaAssetsRequestSchema = z.object({
  symbols: z.array(z.string().min(1).max(10)).min(1).max(2),
});
export type ValidateAlpacaAssetsRequest = z.infer<
  typeof ValidateAlpacaAssetsRequestSchema
>;

export const BrokerEnvironmentSchema = z.enum(["paper", "live"]);
export type BrokerEnvironment = z.infer<typeof BrokerEnvironmentSchema>;

export const BrokerCredentialStatusSchema = z.enum([
  "pending_validation",
  "active",
  "invalid",
  "revoked",
  "rotated",
]);
export type BrokerCredentialStatus = z.infer<
  typeof BrokerCredentialStatusSchema
>;

export const BrokerCredentialReadinessStatusSchema = z.enum([
  "stored",
  "validated",
  "invalid",
  "revoked",
  "rotated",
]);
export type BrokerCredentialReadinessStatus = z.infer<
  typeof BrokerCredentialReadinessStatusSchema
>;

export const BrokerCredentialValidationStatusSchema = z.enum([
  "validated",
  "pending",
  "unavailable",
  "failed",
  "revoked",
  "rotated",
]);
export type BrokerCredentialValidationStatus = z.infer<
  typeof BrokerCredentialValidationStatusSchema
>;

export const BrokerCredentialOperationalStatusSchema = z.enum([
  "ready",
  "pending_validation",
  "unavailable",
  "disabled",
]);
export type BrokerCredentialOperationalStatus = z.infer<
  typeof BrokerCredentialOperationalStatusSchema
>;

export const CreateAlpacaBrokerCredentialRequestSchema = z.object({
  environment: BrokerEnvironmentSchema.default("paper"),
  nickname: z.string().min(1).max(80).default("Alpaca Paper"),
  apiKey: z.string().min(1),
  apiSecret: z.string().min(1),
  isDefault: z.boolean().default(true),
});
export type CreateAlpacaBrokerCredentialRequest = z.infer<
  typeof CreateAlpacaBrokerCredentialRequestSchema
>;

export const UpdateBrokerCredentialRequestSchema = z.object({
  isDefault: z.boolean().optional(),
  apiKey: z.string().min(1).optional(),
  apiSecret: z.string().min(1).optional(),
  appKey: z.string().min(1).optional(),
  appSecret: z.string().min(1).optional(),
  refreshToken: z.string().min(1).optional(),
  redirectUri: z.string().min(1).max(300).optional(),
  base64PrivateKey: z.string().min(1).optional(),
});
export type UpdateBrokerCredentialRequest = z.infer<
  typeof UpdateBrokerCredentialRequestSchema
>;

export const ValidateAlpacaBrokerCredentialRequestSchema = z.object({
  environment: BrokerEnvironmentSchema.default("paper"),
  apiKey: z.string().min(1),
  apiSecret: z.string().min(1),
});
export type ValidateAlpacaBrokerCredentialRequest = z.infer<
  typeof ValidateAlpacaBrokerCredentialRequestSchema
>;

export const BrokerProviderSchema = z.enum(["alpaca", "schwab", "robinhood"]);
export type BrokerProvider = z.infer<typeof BrokerProviderSchema>;

export const CreateSchwabBrokerCredentialRequestSchema = z.object({
  environment: z.literal("live").default("live"),
  nickname: z.string().min(1).max(80).default("Charles Schwab"),
  appKey: z.string().min(1),
  appSecret: z.string().min(1),
  refreshToken: z.string().min(1),
  redirectUri: z.string().min(1).max(300),
  accountHash: z.string().min(1).max(160),
  isDefault: z.boolean().default(true),
});
export type CreateSchwabBrokerCredentialRequest = z.infer<
  typeof CreateSchwabBrokerCredentialRequestSchema
>;

export const SchwabBrokerAccountSelectionRequestSchema = z.object({
  accountHash: z.string().min(1).max(160),
  nickname: z.string().min(1).max(80).nullable().optional(),
});
export type SchwabBrokerAccountSelectionRequest = z.infer<
  typeof SchwabBrokerAccountSelectionRequestSchema
>;

export const CreateSchwabBrokerCredentialsRequestSchema = z.object({
  environment: z.literal("live").default("live"),
  nickname: z.string().min(1).max(80).default("Charles Schwab"),
  appKey: z.string().min(1),
  appSecret: z.string().min(1),
  refreshToken: z.string().min(1),
  redirectUri: z.string().min(1).max(300),
  accounts: z.array(SchwabBrokerAccountSelectionRequestSchema).min(1).max(25),
  defaultAccountHash: z.string().min(1).max(160).nullable().optional(),
});
export type CreateSchwabBrokerCredentialsRequest = z.infer<
  typeof CreateSchwabBrokerCredentialsRequestSchema
>;

export const SchwabOAuthStartRequestSchema = z.object({
  environment: z.literal("live").default("live"),
  appKey: z.string().min(1).max(200),
  redirectUri: z.string().min(1).max(300),
});
export type SchwabOAuthStartRequest = z.infer<
  typeof SchwabOAuthStartRequestSchema
>;

export const SchwabOAuthStartResponseSchema = z.object({
  provider: z.literal("schwab"),
  environment: z.literal("live"),
  authorizationUrl: z.string().url(),
  state: z.string().min(1),
  expiresAt: z.string().datetime(),
});
export type SchwabOAuthStartResponse = z.infer<
  typeof SchwabOAuthStartResponseSchema
>;

export const SchwabOAuthConnectRequestSchema = z.object({
  environment: z.literal("live").default("live"),
  nickname: z.string().min(1).max(80).default("Charles Schwab"),
  appKey: z.string().min(1),
  appSecret: z.string().min(1),
  code: z.string().min(1),
  redirectUri: z.string().min(1).max(300),
  state: z.string().min(1).max(4096),
  accounts: z.array(SchwabBrokerAccountSelectionRequestSchema).min(1).max(25),
  defaultAccountHash: z.string().min(1).max(160).nullable().optional(),
});
export type SchwabOAuthConnectRequest = z.infer<
  typeof SchwabOAuthConnectRequestSchema
>;

export const SchwabOAuthAccountDiscoveryRequestSchema = z.object({
  environment: z.literal("live").default("live"),
  appKey: z.string().min(1),
  appSecret: z.string().min(1),
  code: z.string().min(1),
  redirectUri: z.string().min(1).max(300),
  state: z.string().min(1).max(4096),
});
export type SchwabOAuthAccountDiscoveryRequest = z.infer<
  typeof SchwabOAuthAccountDiscoveryRequestSchema
>;

export const SchwabDiscoveredAccountSchema = z.object({
  accountHash: z.string().min(1),
  accountNumberLast4: z.string().min(1).nullable(),
  displayName: z.string().min(1),
});
export type SchwabDiscoveredAccount = z.infer<
  typeof SchwabDiscoveredAccountSchema
>;

export const SchwabOAuthAccountDiscoveryResponseSchema = z.object({
  provider: z.literal("schwab"),
  environment: z.literal("live"),
  oauthExchangeToken: z.string().min(1),
  accounts: z.array(SchwabDiscoveredAccountSchema),
  expiresAt: z.string().datetime(),
});
export type SchwabOAuthAccountDiscoveryResponse = z.infer<
  typeof SchwabOAuthAccountDiscoveryResponseSchema
>;

export const SchwabOAuthConnectDiscoveredAccountsRequestSchema = z.object({
  environment: z.literal("live").default("live"),
  nickname: z.string().min(1).max(80).default("Charles Schwab"),
  oauthExchangeToken: z.string().min(1),
  accounts: z.array(SchwabBrokerAccountSelectionRequestSchema).min(1).max(25),
  defaultAccountHash: z.string().min(1).max(160).nullable().optional(),
});
export type SchwabOAuthConnectDiscoveredAccountsRequest = z.infer<
  typeof SchwabOAuthConnectDiscoveredAccountsRequestSchema
>;

export const CreateRobinhoodBrokerCredentialRequestSchema = z.object({
  environment: z.literal("live").default("live"),
  nickname: z.string().min(1).max(80).default("Robinhood Crypto"),
  apiKey: z.string().min(1),
  base64PrivateKey: z.string().min(1),
  accountNumber: z.string().min(1).max(80),
  apiVersion: z.literal("v2").default("v2"),
  isDefault: z.boolean().default(true),
});
export type CreateRobinhoodBrokerCredentialRequest = z.infer<
  typeof CreateRobinhoodBrokerCredentialRequestSchema
>;

export const RobinhoodCryptoAccountSelectionRequestSchema = z.object({
  accountNumber: z.string().min(1).max(80),
  nickname: z.string().min(1).max(80).nullable().optional(),
});
export type RobinhoodCryptoAccountSelectionRequest = z.infer<
  typeof RobinhoodCryptoAccountSelectionRequestSchema
>;

export const CreateRobinhoodBrokerCredentialsRequestSchema = z.object({
  environment: z.literal("live").default("live"),
  nickname: z.string().min(1).max(80).default("Robinhood Crypto"),
  apiKey: z.string().min(1),
  base64PrivateKey: z.string().min(1),
  accounts: z.array(RobinhoodCryptoAccountSelectionRequestSchema).min(1).max(25),
  defaultAccountNumber: z.string().min(1).max(80).nullable().optional(),
  apiVersion: z.literal("v2").default("v2"),
});
export type CreateRobinhoodBrokerCredentialsRequest = z.infer<
  typeof CreateRobinhoodBrokerCredentialsRequestSchema
>;

export const RobinhoodCryptoAccountDiscoveryRequestSchema = z.object({
  environment: z.literal("live").default("live"),
  apiKey: z.string().min(1),
  base64PrivateKey: z.string().min(1),
});
export type RobinhoodCryptoAccountDiscoveryRequest = z.infer<
  typeof RobinhoodCryptoAccountDiscoveryRequestSchema
>;

export const RobinhoodCryptoDiscoveredAccountSchema = z.object({
  accountNumber: z.string().min(1),
  accountNumberLast4: z.string().min(1).nullable(),
  displayName: z.string().min(1),
  status: z.string().min(1),
  buyingPower: z.string().min(1).nullable().optional(),
  buyingPowerCurrency: z.string().min(1).nullable().optional(),
  feeTier: z.string().min(1).nullable().optional(),
});
export type RobinhoodCryptoDiscoveredAccount = z.infer<
  typeof RobinhoodCryptoDiscoveredAccountSchema
>;

export const RobinhoodCryptoAccountDiscoveryResponseSchema = z.object({
  provider: z.literal("robinhood"),
  environment: z.literal("live"),
  accounts: z.array(RobinhoodCryptoDiscoveredAccountSchema),
  requestMetadata: z.array(ProviderRequestMetadataSchema),
});
export type RobinhoodCryptoAccountDiscoveryResponse = z.infer<
  typeof RobinhoodCryptoAccountDiscoveryResponseSchema
>;

export const BrokerCredentialFieldSchema = z.object({
  key: z.string().min(1),
  label: z.string().min(1),
  required: z.boolean(),
  secret: z.boolean(),
  helpText: z.string().min(1),
});
export type BrokerCredentialField = z.infer<
  typeof BrokerCredentialFieldSchema
>;

export const BrokerCapabilitySchema = z.enum([
  "credential_storage",
  "credential_validation",
  "account_discovery",
  "account_read",
  "portfolio_sync",
  "positions_read",
  "orders_read",
  "fills_read",
  "market_data",
  "order_preview",
  "order_submit",
  "order_modify",
  "order_cancel",
  "paper_trading",
  "live_trading",
]);
export type BrokerCapability = z.infer<typeof BrokerCapabilitySchema>;

export const PredictionMarketVenueProviderSchema = z.enum(["polymarket"]);
export type PredictionMarketVenueProvider = z.infer<
  typeof PredictionMarketVenueProviderSchema
>;

export const PredictionMarketCapabilitySchema = z.enum([
  "market_discovery",
  "market_data",
  "orderbook_read",
  "watchlist",
  "simulated_trading",
  "strategy_ideas",
  "operations_readiness",
  "credential_storage",
  "credential_validation",
  "geoblock_check",
  "order_preview",
  "order_submit",
  "order_cancel",
  "position_sync",
  "resolution_sync",
  "redeem",
]);
export type PredictionMarketCapability = z.infer<
  typeof PredictionMarketCapabilitySchema
>;

export const PredictionMarketExecutionStatusSchema = z.enum([
  "read_only",
  "disabled",
  "enabled",
]);
export type PredictionMarketExecutionStatus = z.infer<
  typeof PredictionMarketExecutionStatusSchema
>;

export const PredictionMarketIntegrationSetupSchema = z.object({
  provider: PredictionMarketVenueProviderSchema,
  label: z.string().min(1),
  venueType: z.literal("prediction_market"),
  tradingScope: z.string().min(1),
  supportedEnvironments: z.array(z.enum(["public", "live"])),
  supportedCollateralCurrencies: z.array(z.string().min(1)),
  supportedAssetClasses: z.array(z.string().min(1)),
  capabilities: z.array(PredictionMarketCapabilitySchema),
  executionStatus: PredictionMarketExecutionStatusSchema,
  officialDocsUrl: z.string().url(),
  requiredFields: z.array(BrokerCredentialFieldSchema),
  setupSteps: z.array(z.string().min(1)),
  limitations: z.array(z.string().min(1)),
});
export type PredictionMarketIntegrationSetup = z.infer<
  typeof PredictionMarketIntegrationSetupSchema
>;

export const PredictionMarketStatusSchema = z.enum([
  "open",
  "closed",
  "resolved",
]);
export type PredictionMarketStatus = z.infer<typeof PredictionMarketStatusSchema>;

export const PredictionMarketDataStatusSchema = z.enum([
  "fresh",
  "stale",
  "incomplete",
  "missing",
]);
export type PredictionMarketDataStatus = z.infer<
  typeof PredictionMarketDataStatusSchema
>;

export const PredictionMarketResolutionStatusSchema = z.enum([
  "pending",
  "resolved",
  "disputed",
  "voided",
  "unknown",
]);
export type PredictionMarketResolutionStatus = z.infer<
  typeof PredictionMarketResolutionStatusSchema
>;

export const PredictionMarketOutcomeSchema = z.object({
  outcomeTokenId: z.string().min(1),
  label: z.string().min(1),
  price: z.number().min(0).max(1).nullable(),
});
export type PredictionMarketOutcome = z.infer<
  typeof PredictionMarketOutcomeSchema
>;

export const PredictionMarketSearchResultSchema = z.object({
  provider: PredictionMarketVenueProviderSchema,
  eventId: z.string().min(1),
  eventSlug: z.string().min(1),
  eventTitle: z.string().min(1),
  marketId: z.string().min(1),
  marketSlug: z.string().min(1),
  marketQuestion: z.string().min(1),
  conditionId: z.string().min(1),
  status: PredictionMarketStatusSchema,
  category: z.string().min(1),
  tags: z.array(z.string().min(1)),
  volumeUsd: z.number().nonnegative(),
  liquidityUsd: z.number().nonnegative(),
  closeTime: z.string().datetime().nullable(),
  resolutionStatus: PredictionMarketResolutionStatusSchema,
  resolutionSource: z.string().min(1).nullable(),
  resolvedOutcomeTokenId: z.string().min(1).nullable(),
  resolvedOutcomeLabel: z.string().min(1).nullable(),
  resolutionCheckedAt: z.string().datetime().nullable(),
  outcomes: z.array(PredictionMarketOutcomeSchema).min(1),
  dataStatus: PredictionMarketDataStatusSchema,
  lastSyncedAt: z.string().datetime(),
});
export type PredictionMarketSearchResult = z.infer<
  typeof PredictionMarketSearchResultSchema
>;

export const PredictionMarketSearchResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  query: z.string(),
  status: PredictionMarketStatusSchema.nullable(),
  source: z.enum(["static_sample", "unavailable"]),
  rawPayloadStored: z.literal(false),
  generatedAt: z.string().datetime(),
  markets: z.array(PredictionMarketSearchResultSchema),
});
export type PredictionMarketSearchResponse = z.infer<
  typeof PredictionMarketSearchResponseSchema
>;

export const PredictionMarketDetailResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  source: z.literal("static_sample"),
  rawPayloadStored: z.literal(false),
  generatedAt: z.string().datetime(),
  market: PredictionMarketSearchResultSchema,
  relatedMarkets: z.array(PredictionMarketSearchResultSchema),
});
export type PredictionMarketDetailResponse = z.infer<
  typeof PredictionMarketDetailResponseSchema
>;

export const PredictionMarketMetadataSyncGateStatusSchema =
  z.enum(["blocked"]);
export type PredictionMarketMetadataSyncGateStatus = z.infer<
  typeof PredictionMarketMetadataSyncGateStatusSchema
>;

export const PredictionMarketMetadataSyncGateResponseSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  eventId: z.string().min(1),
  marketId: z.string().min(1),
  marketQuestion: z.string().min(1),
  syncStatus: PredictionMarketMetadataSyncGateStatusSchema,
  syncAccepted: z.literal(false),
  workerJobQueued: z.literal(false),
  providerRequestAttempted: z.literal(false),
  rawPayloadStored: z.literal(false),
  source: z.literal("static_policy_gate"),
  generatedAt: z.string().datetime(),
  blockedReasonCodes: z.array(z.string().min(1)),
  blockedReasons: z.array(z.string().min(1)),
});
export type PredictionMarketMetadataSyncGateResponse = z.infer<
  typeof PredictionMarketMetadataSyncGateResponseSchema
>;

export const PredictionMarketOrderbookLevelSchema = z.object({
  price: z.number().min(0).max(1),
  size: z.number().nonnegative(),
});
export type PredictionMarketOrderbookLevel = z.infer<
  typeof PredictionMarketOrderbookLevelSchema
>;

export const PredictionMarketPriceHistoryPointSchema = z.object({
  timestamp: z.string().datetime(),
  price: z.number().min(0).max(1),
  volumeUsd: z.number().nonnegative(),
});
export type PredictionMarketPriceHistoryPoint = z.infer<
  typeof PredictionMarketPriceHistoryPointSchema
>;

export const PredictionMarketOutcomeOrderbookSchema = z.object({
  outcomeTokenId: z.string().min(1),
  label: z.string().min(1),
  dataStatus: PredictionMarketDataStatusSchema,
  bids: z.array(PredictionMarketOrderbookLevelSchema),
  asks: z.array(PredictionMarketOrderbookLevelSchema),
  bestBid: z.number().min(0).max(1).nullable(),
  bestAsk: z.number().min(0).max(1).nullable(),
  midpoint: z.number().min(0).max(1).nullable(),
  spread: z.number().min(0).max(1).nullable(),
  lastTradePrice: z.number().min(0).max(1).nullable(),
  depthUsd: z.number().nonnegative(),
  priceHistory: z.array(PredictionMarketPriceHistoryPointSchema),
  lastSyncedAt: z.string().datetime(),
});
export type PredictionMarketOutcomeOrderbook = z.infer<
  typeof PredictionMarketOutcomeOrderbookSchema
>;

export const PredictionMarketOrderbookResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  marketId: z.string().min(1),
  source: z.literal("static_sample"),
  rawPayloadStored: z.literal(false),
  generatedAt: z.string().datetime(),
  outcomes: z.array(PredictionMarketOutcomeOrderbookSchema),
});
export type PredictionMarketOrderbookResponse = z.infer<
  typeof PredictionMarketOrderbookResponseSchema
>;

export const PredictionMarketOrderbookSyncGateStatusSchema =
  z.enum(["blocked"]);
export type PredictionMarketOrderbookSyncGateStatus = z.infer<
  typeof PredictionMarketOrderbookSyncGateStatusSchema
>;

export const PredictionMarketOrderbookSyncGateResponseSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  marketId: z.string().min(1),
  marketQuestion: z.string().min(1),
  syncStatus: PredictionMarketOrderbookSyncGateStatusSchema,
  syncAccepted: z.literal(false),
  workerJobQueued: z.literal(false),
  providerRequestAttempted: z.literal(false),
  rawPayloadStored: z.literal(false),
  source: z.literal("static_policy_gate"),
  generatedAt: z.string().datetime(),
  blockedReasonCodes: z.array(z.string().min(1)),
  blockedReasons: z.array(z.string().min(1)),
});
export type PredictionMarketOrderbookSyncGateResponse = z.infer<
  typeof PredictionMarketOrderbookSyncGateResponseSchema
>;

export const PredictionMarketSimulatedOrderSideSchema = z.enum(["buy"]);
export type PredictionMarketSimulatedOrderSide = z.infer<
  typeof PredictionMarketSimulatedOrderSideSchema
>;

export const PredictionMarketSimulatedOrderTypeSchema = z.enum(["limit"]);
export type PredictionMarketSimulatedOrderType = z.infer<
  typeof PredictionMarketSimulatedOrderTypeSchema
>;

export const PredictionMarketSimulatedOrderPreviewSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  marketId: z.string().min(1),
  marketQuestion: z.string().min(1),
  outcomeTokenId: z.string().min(1),
  outcomeLabel: z.string().min(1),
  side: PredictionMarketSimulatedOrderSideSchema,
  orderType: PredictionMarketSimulatedOrderTypeSchema,
  size: z.number().positive(),
  limitPrice: z.number().min(0).max(1),
  impliedProbability: z.number().min(0).max(1),
  estimatedFillPrice: z.number().min(0).max(1).nullable(),
  estimatedFilledSize: z.number().nonnegative(),
  remainingSize: z.number().nonnegative(),
  estimatedCostUsd: z.number().nonnegative(),
  maxLossUsd: z.number().nonnegative(),
  maxPayoutUsd: z.number().nonnegative(),
  scenarioIfWinUsd: z.number(),
  scenarioIfLoseUsd: z.number(),
  liquidityAvailable: z.number().nonnegative(),
  slippage: z.number().nullable(),
  dataStatus: PredictionMarketDataStatusSchema,
  source: z.literal("static_orderbook_sample"),
  simulationOnly: z.literal(true),
  warnings: z.array(z.string().min(1)),
  createdAt: z.string().datetime(),
  expiresAt: z.string().datetime(),
});
export type PredictionMarketSimulatedOrderPreview = z.infer<
  typeof PredictionMarketSimulatedOrderPreviewSchema
>;

export const PredictionMarketSimulatedOrderPreviewsResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  source: z.literal("memory"),
  generatedAt: z.string().datetime(),
  previews: z.array(PredictionMarketSimulatedOrderPreviewSchema),
});
export type PredictionMarketSimulatedOrderPreviewsResponse = z.infer<
  typeof PredictionMarketSimulatedOrderPreviewsResponseSchema
>;

export const CreatePredictionMarketSimulatedOrderPreviewRequestSchema =
  z.object({
    marketId: z.string().min(1),
    outcomeTokenId: z.string().min(1),
    side: PredictionMarketSimulatedOrderSideSchema,
    orderType: PredictionMarketSimulatedOrderTypeSchema,
    size: z.number().positive(),
    limitPrice: z.number().min(0).max(1),
  });
export type CreatePredictionMarketSimulatedOrderPreviewRequest = z.infer<
  typeof CreatePredictionMarketSimulatedOrderPreviewRequestSchema
>;

export const PredictionMarketRealOrderPreviewStatusSchema =
  z.enum(["blocked"]);
export type PredictionMarketRealOrderPreviewStatus = z.infer<
  typeof PredictionMarketRealOrderPreviewStatusSchema
>;

export const PredictionMarketRealOrderPreviewGateResponseSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  marketId: z.string().min(1),
  marketQuestion: z.string().min(1),
  outcomeTokenId: z.string().min(1),
  outcomeLabel: z.string().min(1),
  side: PredictionMarketSimulatedOrderSideSchema,
  orderType: PredictionMarketSimulatedOrderTypeSchema,
  size: z.number().positive(),
  limitPrice: z.number().min(0).max(1),
  requestedCostUsd: z.number().nonnegative(),
  status: PredictionMarketRealOrderPreviewStatusSchema,
  submitEnabled: z.literal(false),
  providerRequestAttempted: z.literal(false),
  providerOrderId: z.null(),
  rawPayloadStored: z.literal(false),
  previewExpiresAt: z.null(),
  source: z.literal("static_policy_gate"),
  blockedReasonCodes: z.array(z.string().min(1)),
  blockedReasons: z.array(z.string().min(1)),
  createdAt: z.string().datetime(),
});
export type PredictionMarketRealOrderPreviewGateResponse = z.infer<
  typeof PredictionMarketRealOrderPreviewGateResponseSchema
>;

export const CreatePredictionMarketRealOrderPreviewRequestSchema = z.object({
  marketId: z.string().min(1),
  outcomeTokenId: z.string().min(1),
  side: PredictionMarketSimulatedOrderSideSchema,
  orderType: PredictionMarketSimulatedOrderTypeSchema,
  size: z.number().positive(),
  limitPrice: z.number().min(0).max(1),
});
export type CreatePredictionMarketRealOrderPreviewRequest = z.infer<
  typeof CreatePredictionMarketRealOrderPreviewRequestSchema
>;

export const PredictionMarketRealOrderSubmitStatusSchema =
  z.enum(["blocked"]);
export type PredictionMarketRealOrderSubmitStatus = z.infer<
  typeof PredictionMarketRealOrderSubmitStatusSchema
>;

export const PredictionMarketRealOrderSubmitGateResponseSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  previewId: z.string().min(1),
  idempotencyKey: z.string().min(1),
  status: PredictionMarketRealOrderSubmitStatusSchema,
  submitAccepted: z.literal(false),
  providerRequestAttempted: z.literal(false),
  providerOrderId: z.null(),
  rawPayloadStored: z.literal(false),
  source: z.literal("static_policy_gate"),
  blockedReasonCodes: z.array(z.string().min(1)),
  blockedReasons: z.array(z.string().min(1)),
  createdAt: z.string().datetime(),
});
export type PredictionMarketRealOrderSubmitGateResponse = z.infer<
  typeof PredictionMarketRealOrderSubmitGateResponseSchema
>;

export const PredictionMarketRealOrderCancelStatusSchema =
  z.enum(["blocked"]);
export type PredictionMarketRealOrderCancelStatus = z.infer<
  typeof PredictionMarketRealOrderCancelStatusSchema
>;

export const PredictionMarketRealOrderCancelGateResponseSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  orderId: z.string().min(1),
  status: PredictionMarketRealOrderCancelStatusSchema,
  cancelAccepted: z.literal(false),
  providerRequestAttempted: z.literal(false),
  providerOrderId: z.null(),
  rawPayloadStored: z.literal(false),
  source: z.literal("static_policy_gate"),
  blockedReasonCodes: z.array(z.string().min(1)),
  blockedReasons: z.array(z.string().min(1)),
  createdAt: z.string().datetime(),
});
export type PredictionMarketRealOrderCancelGateResponse = z.infer<
  typeof PredictionMarketRealOrderCancelGateResponseSchema
>;

export const PredictionMarketRealOrderReconciliationGateStatusSchema =
  z.enum(["blocked"]);
export type PredictionMarketRealOrderReconciliationGateStatus = z.infer<
  typeof PredictionMarketRealOrderReconciliationGateStatusSchema
>;

export const PredictionMarketRealOrderReconciliationGateResponseSchema =
  z.object({
    id: z.string().min(1),
    platformAccountId: z.string().min(1),
    provider: PredictionMarketVenueProviderSchema,
    reconciliationStatus: PredictionMarketRealOrderReconciliationGateStatusSchema,
    reconciliationAccepted: z.literal(false),
    workerJobQueued: z.literal(false),
    providerRequestAttempted: z.literal(false),
    rawPayloadStored: z.literal(false),
    source: z.literal("static_policy_gate"),
    blockedReasonCodes: z.array(z.string().min(1)),
    blockedReasons: z.array(z.string().min(1)),
    createdAt: z.string().datetime(),
  });
export type PredictionMarketRealOrderReconciliationGateResponse = z.infer<
  typeof PredictionMarketRealOrderReconciliationGateResponseSchema
>;

export const CreatePredictionMarketRealOrderSubmitRequestSchema = z.object({
  previewId: z.string().min(1),
  idempotencyKey: z.string().min(1),
});
export type CreatePredictionMarketRealOrderSubmitRequest = z.infer<
  typeof CreatePredictionMarketRealOrderSubmitRequestSchema
>;

export const PredictionMarketRealOrderStatusSchema = z.enum([
  "pending",
  "open",
  "partially_filled",
  "filled",
  "canceled",
  "rejected",
  "failed",
  "settlement_pending",
]);
export type PredictionMarketRealOrderStatus = z.infer<
  typeof PredictionMarketRealOrderStatusSchema
>;

export const PredictionMarketOrderReconciliationStatusSchema = z.enum([
  "not_started",
  "pending",
  "reconciled",
  "unavailable",
]);
export type PredictionMarketOrderReconciliationStatus = z.infer<
  typeof PredictionMarketOrderReconciliationStatusSchema
>;

export const PredictionMarketRealOrderSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  marketId: z.string().min(1),
  marketQuestion: z.string().min(1),
  outcomeTokenId: z.string().min(1),
  outcomeLabel: z.string().min(1),
  side: PredictionMarketSimulatedOrderSideSchema,
  orderType: PredictionMarketSimulatedOrderTypeSchema,
  size: z.number().positive(),
  limitPrice: z.number().min(0).max(1),
  filledSize: z.number().nonnegative(),
  averageFillPrice: z.number().min(0).max(1).nullable(),
  status: PredictionMarketRealOrderStatusSchema,
  providerOrderId: z.string().nullable(),
  providerStatus: z.string().nullable(),
  submittedAt: z.string().datetime().nullable(),
  updatedAt: z.string().datetime(),
  cancelSupported: z.literal(false),
  reconciliationStatus: PredictionMarketOrderReconciliationStatusSchema,
  rawPayloadStored: z.literal(false),
});
export type PredictionMarketRealOrder = z.infer<
  typeof PredictionMarketRealOrderSchema
>;

export const PredictionMarketRealOrdersResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  source: z.literal("static_policy_gate"),
  rawPayloadStored: z.literal(false),
  generatedAt: z.string().datetime(),
  filters: z.object({
    marketId: z.string().nullable(),
    status: PredictionMarketRealOrderStatusSchema.nullable(),
  }),
  orders: z.array(PredictionMarketRealOrderSchema),
});
export type PredictionMarketRealOrdersResponse = z.infer<
  typeof PredictionMarketRealOrdersResponseSchema
>;

export const PredictionMarketPositionStatusSchema = z.enum([
  "open",
  "closed",
  "resolved",
  "redeemable",
]);
export type PredictionMarketPositionStatus = z.infer<
  typeof PredictionMarketPositionStatusSchema
>;

export const PredictionMarketPositionResolutionStatusSchema = z.enum([
  "pending",
  "won",
  "lost",
  "voided",
  "redeemable",
  "unknown",
]);
export type PredictionMarketPositionResolutionStatus = z.infer<
  typeof PredictionMarketPositionResolutionStatusSchema
>;

export const PredictionMarketPositionSyncStatusSchema = z.enum([
  "not_configured",
  "pending",
  "synced",
  "stale",
  "unavailable",
]);
export type PredictionMarketPositionSyncStatus = z.infer<
  typeof PredictionMarketPositionSyncStatusSchema
>;

export const PredictionMarketPositionSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  eventId: z.string().min(1),
  eventTitle: z.string().min(1),
  marketId: z.string().min(1),
  marketQuestion: z.string().min(1),
  conditionId: z.string().min(1),
  outcomeTokenId: z.string().min(1),
  outcomeLabel: z.string().min(1),
  quantity: z.number().nonnegative(),
  averageEntryPrice: z.number().min(0).max(1).nullable(),
  currentPrice: z.number().min(0).max(1).nullable(),
  currentEstimatedValueUsd: z.number().nonnegative().nullable(),
  costBasisUsd: z.number().nonnegative().nullable(),
  unrealizedPnlUsd: z.number().nullable(),
  realizedPnlUsd: z.number().nullable(),
  redeemableUsd: z.number().nonnegative().nullable(),
  status: PredictionMarketPositionStatusSchema,
  resolutionStatus: PredictionMarketPositionResolutionStatusSchema,
  dataStatus: PredictionMarketDataStatusSchema,
  lastSyncedAt: z.string().datetime().nullable(),
  rawPayloadStored: z.literal(false),
  warnings: z.array(z.string().min(1)),
});
export type PredictionMarketPosition = z.infer<
  typeof PredictionMarketPositionSchema
>;

export const PredictionMarketPositionsResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  source: z.literal("static_policy_gate"),
  syncStatus: PredictionMarketPositionSyncStatusSchema,
  rawPayloadStored: z.literal(false),
  generatedAt: z.string().datetime(),
  filters: z.object({
    status: PredictionMarketPositionStatusSchema.nullable(),
  }),
  warnings: z.array(z.string().min(1)),
  positions: z.array(PredictionMarketPositionSchema),
});
export type PredictionMarketPositionsResponse = z.infer<
  typeof PredictionMarketPositionsResponseSchema
>;

export const PredictionMarketPositionSyncGateStatusSchema =
  z.enum(["blocked"]);
export type PredictionMarketPositionSyncGateStatus = z.infer<
  typeof PredictionMarketPositionSyncGateStatusSchema
>;

export const PredictionMarketPositionSyncGateCheckStatusSchema = z.enum([
  "blocked",
  "not_implemented",
]);
export type PredictionMarketPositionSyncGateCheckStatus = z.infer<
  typeof PredictionMarketPositionSyncGateCheckStatusSchema
>;

export const PredictionMarketPositionSyncGateCheckSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  status: PredictionMarketPositionSyncGateCheckStatusSchema,
  requiredBeforeSync: z.boolean(),
});
export type PredictionMarketPositionSyncGateCheck = z.infer<
  typeof PredictionMarketPositionSyncGateCheckSchema
>;

export const PredictionMarketPositionSyncGateResponseSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  syncStatus: PredictionMarketPositionSyncGateStatusSchema,
  syncAccepted: z.literal(false),
  workerJobQueued: z.literal(false),
  providerRequestAttempted: z.literal(false),
  rawPayloadStored: z.literal(false),
  source: z.literal("static_policy_gate"),
  generatedAt: z.string().datetime(),
  checks: z.array(PredictionMarketPositionSyncGateCheckSchema),
  blockedReasonCodes: z.array(z.string().min(1)),
  blockedReasons: z.array(z.string().min(1)),
});
export type PredictionMarketPositionSyncGateResponse = z.infer<
  typeof PredictionMarketPositionSyncGateResponseSchema
>;

export const PredictionMarketCredentialReadinessStatusSchema = z.enum([
  "not_configured",
  "pending_validation",
  "ready",
  "invalid",
  "disabled",
]);
export type PredictionMarketCredentialReadinessStatus = z.infer<
  typeof PredictionMarketCredentialReadinessStatusSchema
>;

export const PredictionMarketCredentialValidationStatusSchema = z.enum([
  "unavailable",
  "not_validated",
  "valid",
  "invalid",
]);
export type PredictionMarketCredentialValidationStatus = z.infer<
  typeof PredictionMarketCredentialValidationStatusSchema
>;

export const PredictionMarketSecretRequirementSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  storage: z.literal("backend_vault_required"),
  status: z.enum(["required", "stored", "not_supported"]),
});
export type PredictionMarketSecretRequirement = z.infer<
  typeof PredictionMarketSecretRequirementSchema
>;

export const PredictionMarketCredentialReadinessResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  environment: z.literal("live"),
  credentialStatus: PredictionMarketCredentialReadinessStatusSchema,
  validationStatus: PredictionMarketCredentialValidationStatusSchema,
  walletAddress: z.string().nullable(),
  funderAddress: z.string().nullable(),
  lastValidatedAt: z.string().datetime().nullable(),
  executionEnabled: z.literal(false),
  source: z.literal("metadata_only"),
  generatedAt: z.string().datetime(),
  requiredSecrets: z.array(PredictionMarketSecretRequirementSchema),
  blockedReasons: z.array(z.string().min(1)),
});
export type PredictionMarketCredentialReadinessResponse = z.infer<
  typeof PredictionMarketCredentialReadinessResponseSchema
>;

export const PredictionMarketGeoblockStatusSchema = z.enum([
  "not_checked",
  "allowed",
  "blocked",
  "unknown",
  "failed",
]);
export type PredictionMarketGeoblockStatus = z.infer<
  typeof PredictionMarketGeoblockStatusSchema
>;

export const PredictionMarketComplianceStatusSchema = z.enum([
  "not_reviewed",
  "approved",
  "blocked",
]);
export type PredictionMarketComplianceStatus = z.infer<
  typeof PredictionMarketComplianceStatusSchema
>;

export const PredictionMarketComplianceCheckStatusSchema = z.enum([
  "not_checked",
  "passed",
  "blocked",
  "not_implemented",
]);
export type PredictionMarketComplianceCheckStatus = z.infer<
  typeof PredictionMarketComplianceCheckStatusSchema
>;

export const PredictionMarketComplianceCheckSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  status: PredictionMarketComplianceCheckStatusSchema,
  requiredBeforeExecution: z.boolean(),
});
export type PredictionMarketComplianceCheck = z.infer<
  typeof PredictionMarketComplianceCheckSchema
>;

export const PredictionMarketComplianceGateResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  environment: z.literal("live"),
  geoblockStatus: PredictionMarketGeoblockStatusSchema,
  complianceStatus: PredictionMarketComplianceStatusSchema,
  accountExecutionStatus: z.literal("disabled"),
  executionEnabled: z.literal(false),
  requiresRefreshBeforeOrder: z.literal(true),
  source: z.literal("static_policy_gate"),
  checkedAt: z.string().datetime().nullable(),
  generatedAt: z.string().datetime(),
  checks: z.array(PredictionMarketComplianceCheckSchema),
  blockedReasons: z.array(z.string().min(1)),
});
export type PredictionMarketComplianceGateResponse = z.infer<
  typeof PredictionMarketComplianceGateResponseSchema
>;

export const PredictionMarketRedemptionStatusSchema = z.enum(["blocked"]);
export type PredictionMarketRedemptionStatus = z.infer<
  typeof PredictionMarketRedemptionStatusSchema
>;

export const PredictionMarketRedemptionCheckSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  status: PredictionMarketComplianceCheckStatusSchema,
  requiredBeforeRedemption: z.boolean(),
});
export type PredictionMarketRedemptionCheck = z.infer<
  typeof PredictionMarketRedemptionCheckSchema
>;

export const PredictionMarketRedemptionGateResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  environment: z.literal("live"),
  redemptionStatus: PredictionMarketRedemptionStatusSchema,
  redeemEnabled: z.literal(false),
  requiresRefreshBeforeRedeem: z.literal(true),
  providerRequestAttempted: z.literal(false),
  rawPayloadStored: z.literal(false),
  source: z.literal("static_policy_gate"),
  checkedAt: z.string().datetime().nullable(),
  generatedAt: z.string().datetime(),
  checks: z.array(PredictionMarketRedemptionCheckSchema),
  blockedReasonCodes: z.array(z.string().min(1)),
  blockedReasons: z.array(z.string().min(1)),
});
export type PredictionMarketRedemptionGateResponse = z.infer<
  typeof PredictionMarketRedemptionGateResponseSchema
>;

export const PredictionMarketResolutionSyncGateStatusSchema =
  z.enum(["blocked"]);
export type PredictionMarketResolutionSyncGateStatus = z.infer<
  typeof PredictionMarketResolutionSyncGateStatusSchema
>;

export const PredictionMarketResolutionSyncGateCheckSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  status: PredictionMarketComplianceCheckStatusSchema,
  requiredBeforeResolutionSync: z.boolean(),
});
export type PredictionMarketResolutionSyncGateCheck = z.infer<
  typeof PredictionMarketResolutionSyncGateCheckSchema
>;

export const PredictionMarketResolutionSyncGateResponseSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  environment: z.literal("live"),
  syncStatus: PredictionMarketResolutionSyncGateStatusSchema,
  syncAccepted: z.literal(false),
  workerJobQueued: z.literal(false),
  providerRequestAttempted: z.literal(false),
  rawPayloadStored: z.literal(false),
  source: z.literal("static_policy_gate"),
  checkedAt: z.string().datetime().nullable(),
  generatedAt: z.string().datetime(),
  checks: z.array(PredictionMarketResolutionSyncGateCheckSchema),
  blockedReasonCodes: z.array(z.string().min(1)),
  blockedReasons: z.array(z.string().min(1)),
});
export type PredictionMarketResolutionSyncGateResponse = z.infer<
  typeof PredictionMarketResolutionSyncGateResponseSchema
>;

export const PredictionMarketRiskPolicyStatusSchema =
  z.enum(["static_default"]);
export type PredictionMarketRiskPolicyStatus = z.infer<
  typeof PredictionMarketRiskPolicyStatusSchema
>;

export const PredictionMarketRiskPolicyResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  policyStatus: PredictionMarketRiskPolicyStatusSchema,
  enforcementMode: z.literal("metadata_only"),
  source: z.literal("static_default_policy"),
  generatedAt: z.string().datetime(),
  maxOrderNotionalUsd: z.number().nonnegative(),
  maxMarketExposureUsd: z.number().nonnegative(),
  maxEventExposureUsd: z.number().nonnegative(),
  maxCategoryExposureUsd: z.number().nonnegative(),
  minLiquidityUsd: z.number().nonnegative(),
  allowedCategories: z.array(z.string().min(1)),
  blockedCategories: z.array(z.string().min(1)),
  requiresRiskCheckBeforePreview: z.literal(true),
  requiresRiskCheckBeforeSubmit: z.literal(true),
  riskEvaluationEnabled: z.literal(true),
  warnings: z.array(z.string().min(1)),
});
export type PredictionMarketRiskPolicyResponse = z.infer<
  typeof PredictionMarketRiskPolicyResponseSchema
>;

export const PredictionMarketRiskEvaluationStatusSchema = z.enum([
  "passed",
  "blocked",
]);
export type PredictionMarketRiskEvaluationStatus = z.infer<
  typeof PredictionMarketRiskEvaluationStatusSchema
>;

export const PredictionMarketRiskEvaluationCheckSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  status: PredictionMarketRiskEvaluationStatusSchema,
  reasonCodes: z.array(z.string().min(1)),
  observedValueUsd: z.number().nonnegative().nullable(),
  limitValueUsd: z.number().nonnegative().nullable(),
});
export type PredictionMarketRiskEvaluationCheck = z.infer<
  typeof PredictionMarketRiskEvaluationCheckSchema
>;

export const PredictionMarketRiskEvaluationResponseSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  status: PredictionMarketRiskEvaluationStatusSchema,
  enforcementMode: z.literal("standalone_check"),
  enforcementEnabled: z.literal(false),
  marketId: z.string().min(1),
  marketQuestion: z.string().min(1),
  outcomeTokenId: z.string().min(1),
  outcomeLabel: z.string().min(1),
  eventId: z.string().min(1),
  category: z.string().min(1),
  requestedNotionalUsd: z.number().nonnegative(),
  projectedMarketExposureUsd: z.number().nonnegative(),
  projectedEventExposureUsd: z.number().nonnegative(),
  projectedCategoryExposureUsd: z.number().nonnegative(),
  source: z.literal("static_policy_evaluation"),
  generatedAt: z.string().datetime(),
  checks: z.array(PredictionMarketRiskEvaluationCheckSchema),
  warnings: z.array(z.string().min(1)),
});
export type PredictionMarketRiskEvaluationResponse = z.infer<
  typeof PredictionMarketRiskEvaluationResponseSchema
>;

export const CreatePredictionMarketRiskEvaluationRequestSchema = z.object({
  marketId: z.string().min(1),
  outcomeTokenId: z.string().min(1),
  side: PredictionMarketSimulatedOrderSideSchema,
  orderType: PredictionMarketSimulatedOrderTypeSchema,
  size: z.number().positive(),
  limitPrice: z.number().min(0).max(1),
});
export type CreatePredictionMarketRiskEvaluationRequest = z.infer<
  typeof CreatePredictionMarketRiskEvaluationRequestSchema
>;

export const PredictionMarketStrategyStatusSchema = z.enum(["draft"]);
export type PredictionMarketStrategyStatus = z.infer<
  typeof PredictionMarketStrategyStatusSchema
>;

export const PredictionMarketStrategySignalStatusSchema = z.enum([
  "eligible",
  "watch",
  "blocked",
]);
export type PredictionMarketStrategySignalStatus = z.infer<
  typeof PredictionMarketStrategySignalStatusSchema
>;

export const PredictionMarketStrategySimulatedPreviewDraftSchema = z.object({
  marketId: z.string().min(1),
  outcomeTokenId: z.string().min(1),
  side: PredictionMarketSimulatedOrderSideSchema,
  orderType: PredictionMarketSimulatedOrderTypeSchema,
  size: z.number().positive(),
  limitPrice: z.number().min(0).max(1),
  simulationOnly: z.literal(true),
  realExecutionEnabled: z.literal(false),
});
export type PredictionMarketStrategySimulatedPreviewDraft = z.infer<
  typeof PredictionMarketStrategySimulatedPreviewDraftSchema
>;

export const PredictionMarketStrategyCandidateSchema = z.object({
  marketId: z.string().min(1),
  marketQuestion: z.string().min(1),
  eventId: z.string().min(1),
  category: z.string().min(1),
  outcomeTokenId: z.string().min(1),
  outcomeLabel: z.string().min(1),
  currentProbability: z.number().min(0).max(1).nullable(),
  targetProbabilityMin: z.number().min(0).max(1),
  targetProbabilityMax: z.number().min(0).max(1),
  suggestedLimitPrice: z.number().min(0).max(1).nullable(),
  liquidityUsd: z.number().nonnegative(),
  volumeUsd: z.number().nonnegative(),
  signalStatus: PredictionMarketStrategySignalStatusSchema,
  simulatedPreviewEligible: z.boolean(),
  simulatedPreviewDraft:
    PredictionMarketStrategySimulatedPreviewDraftSchema.nullable(),
  realExecutionEnabled: z.literal(false),
  reasonCodes: z.array(z.string().min(1)),
});
export type PredictionMarketStrategyCandidate = z.infer<
  typeof PredictionMarketStrategyCandidateSchema
>;

export const PredictionMarketStrategyIdeaSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  venue: z.literal("polymarket"),
  name: z.string().min(1),
  description: z.string().min(1),
  status: PredictionMarketStrategyStatusSchema,
  source: z.literal("static_strategy_sample"),
  categories: z.array(z.string().min(1)),
  minLiquidityUsd: z.number().nonnegative(),
  probabilityMin: z.number().min(0).max(1),
  probabilityMax: z.number().min(0).max(1),
  simulatedPreviewEnabled: z.literal(true),
  realExecutionEnabled: z.literal(false),
  backtestAvailable: z.literal(true),
  backtestWindowDays: z.number().int().positive(),
  backtestSampleCount: z.number().int().nonnegative(),
  backtestWinRate: z.number().min(0).max(1),
  backtestAverageReturnUsd: z.number(),
  backtestMaxDrawdownUsd: z.number().nonpositive(),
  reasonCodes: z.array(z.string().min(1)),
  candidates: z.array(PredictionMarketStrategyCandidateSchema),
  warnings: z.array(z.string().min(1)),
  createdAt: z.string().datetime(),
  updatedAt: z.string().datetime(),
});
export type PredictionMarketStrategyIdea = z.infer<
  typeof PredictionMarketStrategyIdeaSchema
>;

export const PredictionMarketStrategyIdeasResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  source: z.enum(["static_strategy_sample", "unavailable"]),
  generatedAt: z.string().datetime(),
  strategies: z.array(PredictionMarketStrategyIdeaSchema),
});
export type PredictionMarketStrategyIdeasResponse = z.infer<
  typeof PredictionMarketStrategyIdeasResponseSchema
>;

export const PredictionMarketOperationsReadinessStatusSchema = z.enum([
  "ready",
  "degraded",
  "blocked",
]);
export type PredictionMarketOperationsReadinessStatus = z.infer<
  typeof PredictionMarketOperationsReadinessStatusSchema
>;

export const PredictionMarketOperationsCheckStatusSchema = z.enum([
  "ok",
  "warn",
  "blocked",
]);
export type PredictionMarketOperationsCheckStatus = z.infer<
  typeof PredictionMarketOperationsCheckStatusSchema
>;

export const PredictionMarketOperationsRequiredForSchema = z.enum([
  "read_only",
  "simulation",
  "real_execution",
  "worker_sync",
]);
export type PredictionMarketOperationsRequiredFor = z.infer<
  typeof PredictionMarketOperationsRequiredForSchema
>;

export const PredictionMarketOperationsReadinessCheckSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  status: PredictionMarketOperationsCheckStatusSchema,
  requiredFor: PredictionMarketOperationsRequiredForSchema,
  message: z.string().min(1),
  configuredEnv: z.array(z.string().min(1)),
  missingEnv: z.array(z.string().min(1)),
  reasonCodes: z.array(z.string().min(1)),
});
export type PredictionMarketOperationsReadinessCheck = z.infer<
  typeof PredictionMarketOperationsReadinessCheckSchema
>;

export const PredictionMarketOperationsReadinessResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  status: PredictionMarketOperationsReadinessStatusSchema,
  source: z.literal("runtime_env_metadata"),
  generatedAt: z.string().datetime(),
  providerRequestAttempted: z.literal(false),
  rawPayloadStored: z.literal(false),
  checks: z.array(PredictionMarketOperationsReadinessCheckSchema),
  warnings: z.array(z.string().min(1)),
});
export type PredictionMarketOperationsReadinessResponse = z.infer<
  typeof PredictionMarketOperationsReadinessResponseSchema
>;

export const PredictionMarketResearchConfidenceSchema = z.enum([
  "low",
  "medium",
  "high",
]);
export type PredictionMarketResearchConfidence = z.infer<
  typeof PredictionMarketResearchConfidenceSchema
>;

export const PredictionMarketWatchlistItemSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  marketId: z.string().min(1),
  market: PredictionMarketSearchResultSchema,
  note: z.string().max(240).nullable(),
  tags: z.array(z.string().min(1).max(32)).max(8),
  thesis: z.string().max(1000).nullable(),
  probabilityEstimate: z.number().min(0).max(1).nullable(),
  confidence: PredictionMarketResearchConfidenceSchema.nullable(),
  createdAt: z.string().datetime(),
  updatedAt: z.string().datetime(),
});
export type PredictionMarketWatchlistItem = z.infer<
  typeof PredictionMarketWatchlistItemSchema
>;

export const PredictionMarketWatchlistResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: PredictionMarketVenueProviderSchema,
  source: z.literal("memory"),
  generatedAt: z.string().datetime(),
  items: z.array(PredictionMarketWatchlistItemSchema),
});
export type PredictionMarketWatchlistResponse = z.infer<
  typeof PredictionMarketWatchlistResponseSchema
>;

export const CreatePredictionMarketWatchlistItemRequestSchema = z.object({
  marketId: z.string().min(1),
  note: z.string().max(240).nullable().optional(),
  tags: z.array(z.string().min(1).max(32)).max(8).optional(),
  thesis: z.string().max(1000).nullable().optional(),
  probabilityEstimate: z.number().min(0).max(1).nullable().optional(),
  confidence: PredictionMarketResearchConfidenceSchema.nullable().optional(),
});
export type CreatePredictionMarketWatchlistItemRequest = z.infer<
  typeof CreatePredictionMarketWatchlistItemRequestSchema
>;

export const UpdatePredictionMarketWatchlistItemRequestSchema = z.object({
  note: z.string().max(240).nullable().optional(),
  tags: z.array(z.string().min(1).max(32)).max(8).optional(),
  thesis: z.string().max(1000).nullable().optional(),
  probabilityEstimate: z.number().min(0).max(1).nullable().optional(),
  confidence: PredictionMarketResearchConfidenceSchema.nullable().optional(),
});
export type UpdatePredictionMarketWatchlistItemRequest = z.infer<
  typeof UpdatePredictionMarketWatchlistItemRequestSchema
>;

export const BrokerIntegrationSetupSchema = z.object({
  provider: BrokerProviderSchema,
  label: z.string().min(1),
  tradingScope: z.string().min(1),
  supportedEnvironments: z.array(BrokerEnvironmentSchema),
  supportedAssetClasses: z.array(z.string().min(1)),
  capabilities: z.array(BrokerCapabilitySchema),
  officialDocsUrl: z.string().url(),
  requiredFields: z.array(BrokerCredentialFieldSchema),
  setupSteps: z.array(z.string().min(1)),
  limitations: z.array(z.string().min(1)),
});
export type BrokerIntegrationSetup = z.infer<
  typeof BrokerIntegrationSetupSchema
>;

export const BrokerCredentialSchema = z.object({
  id: z.string().uuid(),
  connectedBrokerAccountId: z.string().uuid(),
  platformAccountId: z.string().min(1),
  provider: BrokerProviderSchema,
  environment: BrokerEnvironmentSchema,
  credentialSource: z.literal("user_supplied"),
  secretLast4: z.string().max(4),
  providerAccountId: z.string().nullable(),
  status: BrokerCredentialStatusSchema,
  readinessStatus: BrokerCredentialReadinessStatusSchema,
  validationStatus: BrokerCredentialValidationStatusSchema,
  syncStatus: BrokerCredentialOperationalStatusSchema,
  executionStatus: BrokerCredentialOperationalStatusSchema,
  isDefault: z.boolean(),
  lastValidatedAt: z.string().datetime().nullable(),
  lastUsedAt: z.string().datetime().nullable(),
  createdAt: z.string().datetime(),
});
export type BrokerCredential = z.infer<typeof BrokerCredentialSchema>;

export const BrokerCredentialValidationSchema = z.object({
  id: z.string().uuid(),
  platformAccountId: z.string().min(1),
  connectedBrokerAccountId: z.string().uuid().nullable(),
  brokerCredentialId: z.string().uuid().nullable(),
  provider: BrokerProviderSchema,
  environment: BrokerEnvironmentSchema,
  outcome: z.enum(["validated", "failed"]),
  providerAccountId: z.string().nullable(),
  providerStatus: z.string().nullable(),
  providerStatusCode: z.number().int().nullable(),
  errorCategory: z.string().nullable(),
  requestMetadata: ProviderRequestMetadataSchema,
  createdAt: z.string().datetime(),
});
export type BrokerCredentialValidation = z.infer<
  typeof BrokerCredentialValidationSchema
>;

export const UpdateBrokerFallbackPolicyRequestSchema = z.object({
  environment: BrokerEnvironmentSchema.default("paper"),
  fallbackAllowed: z.boolean(),
  reason: z.string().max(240).nullable().optional(),
});
export type UpdateBrokerFallbackPolicyRequest = z.infer<
  typeof UpdateBrokerFallbackPolicyRequestSchema
>;

export const BrokerFallbackPolicySchema = z.object({
  id: z.string().uuid().nullable(),
  platformAccountId: z.string().min(1),
  provider: z.literal("alpaca"),
  environment: BrokerEnvironmentSchema,
  fallbackSource: z.literal("env_paper_fallback"),
  fallbackAllowed: z.boolean(),
  fallbackAvailable: z.boolean(),
  status: z.enum(["active", "disabled"]),
  reason: z.string().nullable(),
  displayLabel: z.string().min(1),
  rawCredentialsExposed: z.literal(false),
  lastUsedAt: z.string().datetime().nullable(),
  updatedAt: z.string().datetime().nullable(),
});
export type BrokerFallbackPolicy = z.infer<typeof BrokerFallbackPolicySchema>;

export const BrokerCredentialResolutionSchema = z.object({
  platformAccountId: z.string().min(1),
  provider: BrokerProviderSchema,
  environment: BrokerEnvironmentSchema,
  credentialSource: z.enum(["user_supplied", "env_paper_fallback", "none"]),
  brokerCredentialId: z.string().uuid().nullable(),
  connectedBrokerAccountId: z.string().uuid().nullable(),
  fallbackPolicyId: z.string().uuid().nullable(),
  fallbackAllowed: z.boolean(),
  fallbackAvailable: z.boolean(),
  displayLabel: z.string().min(1),
  reasonCodes: z.array(z.string()),
  credentialAuditEventId: z.string().uuid().nullable(),
  localAuditEventId: z.string().min(1).nullable(),
  rawCredentialsExposed: z.literal(false),
});
export type BrokerCredentialResolution = z.infer<
  typeof BrokerCredentialResolutionSchema
>;

export const BrokerCredentialResolutionRequestSchema = z.object({
  provider: BrokerProviderSchema.default("alpaca"),
  environment: BrokerEnvironmentSchema.default("paper"),
  connectedBrokerAccountId: z.string().min(1).nullable().optional(),
  providerAccountId: z.string().min(1).max(160).nullable().optional(),
});
export type BrokerCredentialResolutionRequest = z.infer<
  typeof BrokerCredentialResolutionRequestSchema
>;

export const StrategyRuleSchema = z.object({
  ruleType: z.enum([
    "trend_following",
    "trend_following_exit",
    "relative_strength_switch",
    "cash_defense",
    "rebalance",
  ]),
  condition: z.enum([
    "price_above_moving_average",
    "price_below_moving_average",
    "primary_relative_strength_above_secondary",
    "cash_defense_price_below_moving_average",
    "allocation_drift_exceeds_threshold",
  ]),
  movingAverageDays: z.number().int().nullable(),
  lookbackDays: z.number().int().nullable().optional(),
  driftThresholdPct: z.number().nullable(),
});
export type StrategyRule = z.infer<typeof StrategyRuleSchema>;

export const ConfidenceLabelSchema = z.enum([
  "LOW",
  "MEDIUM",
  "HIGH",
  "VERY_HIGH",
]);
export type ConfidenceLabel = z.infer<typeof ConfidenceLabelSchema>;

export const ConfidenceStatusSchema = z.enum([
  "draft",
  "validated",
  "backtested",
  "paper_observed",
  "degraded",
  "expired",
]);
export type ConfidenceStatus = z.infer<typeof ConfidenceStatusSchema>;

export const ConfidenceSourceSchema = z.enum([
  "AI_INITIAL",
  "SYSTEM_VALIDATION",
  "BACKTEST",
  "ROBUSTNESS_TEST",
  "PAPER_TRADING",
  "MANUAL_REVIEW",
]);
export type ConfidenceSource = z.infer<typeof ConfidenceSourceSchema>;

export const ConfidenceEvidenceSchema = z.object({
  evidenceId: z.string().min(1),
  evidenceType: z.enum([
    "validation_run",
    "backtest",
    "robustness_check",
    "paper_observation",
    "manual_review",
  ]),
  label: z.string().min(1),
  referenceId: z.string().min(1).nullable(),
  createdAt: z.string().datetime(),
});
export type ConfidenceEvidence = z.infer<typeof ConfidenceEvidenceSchema>;

export const StrategyConfidenceAssessmentSchema = z.object({
  confidenceId: z.string().min(1).default("UNKNOWN"),
  platformAccountId: z.string().min(1),
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  score: z.number().int().min(0).max(100),
  label: ConfidenceLabelSchema,
  status: ConfidenceStatusSchema,
  source: ConfidenceSourceSchema,
  reasonCodes: z.array(z.string()),
  limitations: z.array(z.string()),
  evidence: z.array(ConfidenceEvidenceSchema),
  assessedAt: z.string().datetime(),
});
export type StrategyConfidenceAssessment = z.infer<
  typeof StrategyConfidenceAssessmentSchema
>;

export const StrategyEvidenceAssessmentSchema = z.object({
  confidenceId: z.string().min(1),
  platformAccountId: z.string().min(1),
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  score: z.null(),
  label: z.null(),
  status: z.enum(["backtested", "expired"]),
  source: z.literal("BACKTEST"),
  policyVersion: z.string().min(1),
  reasonCodes: z.array(z.string()),
  limitations: z.array(z.string()),
  missingInputs: z.array(z.string()),
  evidence: z.array(ConfidenceEvidenceSchema),
  sampleSize: z.number().int().nonnegative(),
  dataFeed: z.string().nullable(),
  dataAdjustment: z.string(),
  dataStartDate: z.string(),
  dataEndDate: z.string(),
  dataSnapshotHash: z.string().length(64),
  feesPct: z.number(),
  slippagePct: z.number(),
  missingDataFlags: z.array(z.string()),
  assessedAt: z.string().datetime(),
});
export type StrategyEvidenceAssessment = z.infer<
  typeof StrategyEvidenceAssessmentSchema
>;

export const SingleStockStrategyVersionSchema = z.object({
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  platformAccountId: z.string().min(1),
  name: z.string().min(1),
  version: z.string().min(1),
  strategyType: z.literal("single_stock_vs_cash"),
  lifecycle: z.enum([
    "draft",
    "review",
    "approved",
    "pilot",
    "active",
    "paused",
    "retired",
    "validated",
  ]),
  source: z.enum(["AI_GENERATED", "MANUAL"]),
  universeSymbols: z.tuple([z.string().min(1), z.literal("CASH")]),
  cashBufferPct: z.number().min(0).max(100),
  maxStockAllocationPct: z.number().gt(0).max(100),
  targetStockAllocationPct: z.number().min(0).max(100),
  targetCashAllocationPct: z.number().min(0).max(100),
  entryRule: StrategyRuleSchema,
  exitRule: StrategyRuleSchema,
  rebalanceRule: StrategyRuleSchema,
  riskRules: z.array(z.string()),
  assetValidation: AssetValidationSchema,
  latestConfidence: StrategyConfidenceAssessmentSchema.nullable(),
  versionImmutable: z.boolean(),
  createdAt: z.string().datetime(),
});
export type SingleStockStrategyVersion = z.infer<
  typeof SingleStockStrategyVersionSchema
>;

export const TwoStockStrategyVersionSchema = z.object({
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  platformAccountId: z.string().min(1),
  name: z.string().min(1),
  version: z.string().min(1),
  strategyType: z.literal("two_stock_relative_strength_vs_cash"),
  lifecycle: z.enum([
    "draft",
    "review",
    "approved",
    "pilot",
    "active",
    "paused",
    "retired",
    "validated",
  ]),
  source: z.enum(["AI_GENERATED", "MANUAL"]),
  universeSymbols: z.tuple([
    z.string().min(1),
    z.string().min(1),
    z.literal("CASH"),
  ]),
  cashBufferPct: z.number().min(0).max(100),
  targetStockAllocationsPct: z.tuple([
    z.number().min(0).max(100),
    z.number().min(0).max(100),
  ]),
  targetCashAllocationPct: z.number().min(0).max(100),
  switchRule: StrategyRuleSchema,
  cashDefenseRule: StrategyRuleSchema,
  rebalanceRule: StrategyRuleSchema,
  riskRules: z.array(z.string()),
  assetValidations: z.tuple([AssetValidationSchema, AssetValidationSchema]),
  latestConfidence: StrategyConfidenceAssessmentSchema.nullable(),
  versionImmutable: z.boolean(),
  createdAt: z.string().datetime(),
});
export type TwoStockStrategyVersion = z.infer<
  typeof TwoStockStrategyVersionSchema
>;

export const StrategyVersionSchema = z.discriminatedUnion("strategyType", [
  SingleStockStrategyVersionSchema,
  TwoStockStrategyVersionSchema,
]);
export type StrategyVersion = z.infer<typeof StrategyVersionSchema>;

export const StrategyLifecycleStatusSchema = z.enum([
  "draft",
  "review",
  "approved",
  "pilot",
  "active",
  "paused",
  "retired",
]);
export type StrategyLifecycleStatus = z.infer<
  typeof StrategyLifecycleStatusSchema
>;

export const StrategyPolicySchema = z.object({
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  executionVersionId: z.string().min(1),
  platformAccountId: z.string().min(1),
  name: z.string().min(1),
  strategyType: z.enum([
    "single_stock_vs_cash",
    "two_stock_relative_strength_vs_cash",
  ]),
  lifecycle: StrategyLifecycleStatusSchema,
  cadence: z.enum(["long_term", "daily", "weekly"]),
  thesis: z.string().min(1),
  symbols: z.array(z.string().min(1)).min(1).max(2),
  target: z.object({
    unit: z.enum(["price", "portfolio_value"]),
    value: z.number().nonnegative().nullable(),
    rangeMin: z.number().nonnegative().nullable(),
    rangeMax: z.number().nonnegative().nullable(),
  }),
  executionRules: z.object({
    entry: StrategyRuleSchema.nullable(),
    exit: StrategyRuleSchema.nullable(),
    rebalance: StrategyRuleSchema,
    switch: StrategyRuleSchema.nullable(),
    cashDefense: StrategyRuleSchema.nullable(),
  }),
  reviewDate: z.string().nullable(),
  triggers: z.object({
    sentiment: z.array(z.string()),
    conditions: z.array(z.string()),
  }),
  positionSizePct: z.number().gt(0).max(100).nullable(),
  positionSizeBySymbol: z.record(z.string().min(1), z.number().gt(0).max(100)),
  exitPlan: z.array(z.string()),
  ownerUserId: z.string().min(1),
  draftRequest: CreateStrategyRequestSchema.nullable().optional(),
  policyVersion: z.number().int().positive(),
  approvalHistory: z.array(
    z.object({
      eventId: z.string().min(1),
      platformAccountId: z.string().min(1),
      strategyId: z.string().min(1),
      strategyVersionId: z.string().min(1),
      eventType: z.enum(["created", "lifecycle_changed", "policy_revised"]),
      fromLifecycle: StrategyLifecycleStatusSchema.nullable(),
      toLifecycle: StrategyLifecycleStatusSchema,
      policyVersion: z.number().int().positive(),
      changedFields: z.array(z.string()),
      reason: z.string().min(1),
      evidence: z.array(z.string()),
      actorUserId: z.string().min(1),
      createdAt: z.string().datetime(),
    }),
  ),
  versionImmutable: z.boolean(),
  updatedAt: z.string().datetime(),
});
export type StrategyPolicy = z.infer<typeof StrategyPolicySchema>;

export const UpdateStrategyDraftRequestSchema = z.object({
  expectedPolicyVersion: z.number().int().positive(),
  strategy: CreateStrategyRequestSchema,
});
export type UpdateStrategyDraftRequest = z.infer<
  typeof UpdateStrategyDraftRequestSchema
>;

export const StrategyPolicyRevisionRequestSchema = z.object({
  targetUnit: z.enum(["price", "portfolio_value"]).nullable().optional(),
  targetValue: z.number().nonnegative().nullable().optional(),
  targetRangeMin: z.number().nonnegative().nullable().optional(),
  targetRangeMax: z.number().nonnegative().nullable().optional(),
  exitMovingAverageDays: z.number().int().min(2).max(300).nullable().optional(),
  cashDefenseMovingAverageDays: z
    .number()
    .int()
    .min(2)
    .max(300)
    .nullable()
    .optional(),
  exitPlan: z.array(z.string()).max(12).nullable().optional(),
  reason: z.string().min(1).max(500),
});
export type StrategyPolicyRevisionRequest = z.infer<
  typeof StrategyPolicyRevisionRequestSchema
>;

export const StrategyLifecycleTransitionRequestSchema = z.object({
  lifecycle: StrategyLifecycleStatusSchema,
  reason: z.string().min(1).max(500),
  evidence: z.array(z.string()).max(12).default([]),
});
export type StrategyLifecycleTransitionRequest = z.infer<
  typeof StrategyLifecycleTransitionRequestSchema
>;

export const DecisionActionSchema = z.enum([
  "BUY",
  "HOLD_STOCK",
  "SELL",
  "HOLD_CASH",
  "REBALANCE",
  "PAUSE",
]);
export type DecisionAction = z.infer<typeof DecisionActionSchema>;

export const DecisionRiskStatusSchema = z.enum(["passed", "blocked"]);
export type DecisionRiskStatus = z.infer<typeof DecisionRiskStatusSchema>;

export const DecisionAllocationSchema = z.object({
  symbol: z.string().min(1),
  currentAllocationPct: z.number().min(0).max(100),
  targetAllocationPct: z.number().min(0).max(100),
  driftPct: z.number().min(-100).max(100),
});
export type DecisionAllocation = z.infer<typeof DecisionAllocationSchema>;

export const DecisionConfidenceSnapshotSchema =
  StrategyConfidenceAssessmentSchema.nullable();
export type DecisionConfidenceSnapshot = z.infer<
  typeof DecisionConfidenceSnapshotSchema
>;

export const SingleStockDecisionSchema = z.object({
  decisionId: z.string().min(1),
  platformAccountId: z.string().min(1),
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  strategyType: z.literal("single_stock_vs_cash"),
  action: DecisionActionSchema,
  currentStockAllocationPct: z.number().min(0).max(100),
  targetStockAllocationPct: z.number().min(0).max(100),
  currentCashAllocationPct: z.number().min(0).max(100),
  targetCashAllocationPct: z.number().min(0).max(100),
  driftPct: z.number().min(-100).max(100),
  allocationDrift: z.array(DecisionAllocationSchema),
  dataFreshnessStatus: PortfolioSnapshotSchema.shape.freshnessStatus,
  riskCheckStatus: DecisionRiskStatusSchema,
  orderIntentAllowed: z.boolean(),
  reasonCodes: z.array(z.string()),
  riskReasonCodes: z.array(z.string()),
  confidenceSnapshot: DecisionConfidenceSnapshotSchema,
  evaluatedAt: z.string().datetime(),
});
export type SingleStockDecision = z.infer<typeof SingleStockDecisionSchema>;

export const TwoStockDecisionSchema = z.object({
  decisionId: z.string().min(1),
  platformAccountId: z.string().min(1),
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  strategyType: z.literal("two_stock_relative_strength_vs_cash"),
  action: DecisionActionSchema,
  currentStockAllocationPct: z.number().min(0).max(100),
  targetStockAllocationPct: z.number().min(0).max(100),
  currentCashAllocationPct: z.number().min(0).max(100),
  targetCashAllocationPct: z.number().min(0).max(100),
  driftPct: z.number().min(-100).max(100),
  primarySymbol: z.string().min(1),
  primaryCurrentAllocationPct: z.number().min(0).max(100),
  primaryTargetAllocationPct: z.number().min(0).max(100),
  primaryDriftPct: z.number().min(-100).max(100),
  secondarySymbol: z.string().min(1),
  secondaryCurrentAllocationPct: z.number().min(0).max(100),
  secondaryTargetAllocationPct: z.number().min(0).max(100),
  secondaryDriftPct: z.number().min(-100).max(100),
  allocationDrift: z.array(DecisionAllocationSchema),
  dataFreshnessStatus: PortfolioSnapshotSchema.shape.freshnessStatus,
  riskCheckStatus: DecisionRiskStatusSchema,
  orderIntentAllowed: z.boolean(),
  reasonCodes: z.array(z.string()),
  riskReasonCodes: z.array(z.string()),
  confidenceSnapshot: DecisionConfidenceSnapshotSchema,
  evaluatedAt: z.string().datetime(),
});
export type TwoStockDecision = z.infer<typeof TwoStockDecisionSchema>;

export const DecisionSchema = z.discriminatedUnion("strategyType", [
  SingleStockDecisionSchema,
  TwoStockDecisionSchema,
]);
export type Decision = z.infer<typeof DecisionSchema>;

export const CreateTradeCallRequestSchema = z.object({
  ticker: z.string().min(1).max(10),
  timeframe: z.literal("swing").default("swing"),
  strategyType: z.literal("long_only").default("long_only"),
  minimumRr: z.number().gt(0).max(10).default(2),
  riskPerTradePct: z.number().min(0).max(10).default(0.5),
  avoidEarningsWindow: z.boolean().default(true),
  maxSpreadPct: z.number().gt(0).max(10).default(0.5),
  /** @deprecated Share volume; converted to dollar volume at the latest close. */
  minimumLiquidity: z.number().int().min(0).optional(),
  /** Defaults per feed: sip 20,000,000; iex 500,000; static 0. */
  minimumDollarVolume: z.number().min(0).finite().optional(),
  requireHumanApproval: z.boolean().default(true),
});
export type CreateTradeCallRequest = z.infer<
  typeof CreateTradeCallRequestSchema
>;

export const TradeCallFinalCallSchema = z.enum([
  "BUY_CALL",
  "SELL_CALL",
  "NO_TRADE",
  "DATA_REJECTED",
]);
export type TradeCallFinalCall = z.infer<typeof TradeCallFinalCallSchema>;

export const TradeCallEntryZoneSchema = z.object({
  low: z.number(),
  high: z.number(),
  triggerCondition: z.string().min(1),
}).strict();
export type TradeCallEntryZone = z.infer<typeof TradeCallEntryZoneSchema>;

export const TradeCallTargetSchema = z.object({
  label: z.enum(["T1", "T2", "T3"]),
  price: z.number(),
  basis: z.string().min(1),
  expectedGainPct: z.number(),
}).strict();
export type TradeCallTarget = z.infer<typeof TradeCallTargetSchema>;

export const TradeCallStopLossSchema = z.object({
  price: z.number(),
  basis: z.string().min(1),
  maxLossPctFromEntry: z.number(),
}).strict();
export type TradeCallStopLoss = z.infer<typeof TradeCallStopLossSchema>;

export const TradeCallRiskRewardSchema = z.object({
  riskPerShare: z.number(),
  rewardToT1: z.number(),
  rewardToT2: z.number().nullable(),
  rrToT1: z.number(),
  rrToT2: z.number().nullable(),
  entryPrice: z.number().nullable().optional(),
  invalidationPrice: z.number().nullable().optional(),
  downsidePct: z.number().nullable().optional(),
  upsidePctToT1: z.number().nullable().optional(),
  upsidePctToT2: z.number().nullable().optional(),
}).strict();
export type TradeCallRiskReward = z.infer<typeof TradeCallRiskRewardSchema>;

export const TradeCallScoreBreakdownSchema = z.object({
  technical: z.number().int(),
  riskReward: z.number().int(),
  sourceQuality: z.number().int(),
  total: z.number().int(),
}).strict();
export type TradeCallScoreBreakdown = z.infer<
  typeof TradeCallScoreBreakdownSchema
>;

export const TradeCallVerificationItemSchema = z.object({
  field: z.string().min(1),
  issue: z.string().min(1),
}).strict();
export type TradeCallVerificationItem = z.infer<
  typeof TradeCallVerificationItemSchema
>;

export const TradeCallVerificationSchema = z.object({
  status: z.enum(["PASS", "FAIL"]),
  passesCompleted: z.number().int().min(0),
  failedItems: z.array(TradeCallVerificationItemSchema),
  blockedReasonCodes: z.array(z.string()),
  dataFreshness: z.enum(["PASS", "FAIL"]),
  sourceTraceability: z.enum(["PASS", "FAIL"]),
  calculationReproducibility: z.enum(["PASS", "FAIL"]),
  riskRules: z.enum(["PASS", "FAIL"]),
}).strict();
export type TradeCallVerification = z.infer<
  typeof TradeCallVerificationSchema
>;

export const TradeCallSourceSchema = z.object({
  field: z.string().min(1),
  source: z.string().min(1),
  timestamp: z.string().datetime(),
  urlOrFeedId: z.string().min(1),
  provider: z.string().min(1).nullable().optional(),
  feed: z.string().min(1).nullable().optional(),
  providerRequestIds: z.array(z.string().min(1)).default([]),
}).strict();
export type TradeCallSource = z.infer<typeof TradeCallSourceSchema>;

export const TradeCallAgentOutputSchema = z.object({
  role: z.enum([
    "planner",
    "market_data",
    "technical",
    "risk",
    "synthesis",
    "verifier",
    "explanation",
  ]),
  status: z.enum(["PASS", "FAIL", "NOT_CONFIGURED"]),
  summary: z.string().min(1),
  reasonCodes: z.array(z.string()),
}).strict();
export type TradeCallAgentOutput = z.infer<
  typeof TradeCallAgentOutputSchema
>;

export const TradeCallConfidenceLabelSchema = z.enum([
  "lower",
  "medium",
  "higher",
]);
export type TradeCallConfidenceLabel = z.infer<
  typeof TradeCallConfidenceLabelSchema
>;

export const TradeCallRiskLabelSchema = z.enum(["lower", "moderate", "higher"]);
export type TradeCallRiskLabel = z.infer<typeof TradeCallRiskLabelSchema>;

export const TradeCallProposedActionSchema = z.object({
  id: z.string().min(1),
  action: z.enum([
    "no-action",
    "buy",
    "sell",
    "trim",
    "exit",
    "raise-stop",
    "add",
  ]),
  account: z.string().min(1).nullable(),
  security: z.string().min(1),
  amount: z
    .object({
      unit: z.enum(["shares", "value", "percent"]),
      value: z.number().finite(),
    })
    .strict()
    .nullable(),
  dependsOn: z.array(z.string().min(1)),
}).strict();
export type TradeCallProposedAction = z.infer<
  typeof TradeCallProposedActionSchema
>;

/** Keys of dataAsOf are source names; the API client camelizes them. */
export const TradeCallRoleRecordSchema = z.object({
  role: z.enum([
    "planner",
    "market_data",
    "technical",
    "risk",
    "synthesis",
    "verifier",
    "explanation",
    "tax",
  ]),
  status: z.enum(["complete", "conditional", "blocked"]),
  confidence: TradeCallConfidenceLabelSchema,
  dataAsOf: z.record(z.string().datetime()),
  proposedActions: z.array(TradeCallProposedActionSchema),
  missingInputs: z.array(z.string().min(1)),
  openQuestions: z.array(z.string().min(1)),
  reasonCodes: z.array(z.string()),
  summary: z.string().min(1),
}).strict();
export type TradeCallRoleRecord = z.infer<typeof TradeCallRoleRecordSchema>;

export const TradeCallRankingColumnsSchema = z.object({
  setupType: z.string().min(1).nullable(),
  relativeStrengthPercentile: z.number().min(0).max(100).nullable(),
  rewardRiskT1: z.number().nullable(),
  atrPct: z.number().nullable(),
  dollarVolume: z.number().nullable(),
  distanceToInvalidationPct: z.number().nullable(),
  distanceToInvalidationBasis: z
    .enum(["plan_invalidation", "swing_low"])
    .nullable(),
  eventFlag: z.boolean().nullable(),
  cohortSize: z.number().int().min(0).nullable(),
  /** sha256 of the sorted cohort symbol:input_hash pairs. */
  cohortFingerprint: z.string().regex(/^[0-9a-f]{64}$/).nullable(),
}).strict();
export type TradeCallRankingColumns = z.infer<
  typeof TradeCallRankingColumnsSchema
>;

export const TradeCallPromptActionSchema = z.object({
  action: z.literal("create_paper_preview"),
  label: z.string().min(1),
  enabled: z.boolean(),
  reasonCodes: z.array(z.string()),
}).strict();
export type TradeCallPromptAction = z.infer<
  typeof TradeCallPromptActionSchema
>;

export const TradeSetupTypeSchema = z.enum([
  "breakout_base",
  "pullback_trend",
  "reclaim",
]);
export type TradeSetupType = z.infer<typeof TradeSetupTypeSchema>;

export const TradePlanStateSchema = z.enum([
  "WAITING",
  "ARMED",
  "GAPPED_ABANDON",
  "EXPIRED",
  "INVALIDATED",
  "CONVERTED",
]);
export type TradePlanState = z.infer<typeof TradePlanStateSchema>;

export const TradeCallTriggerSchema = z.object({
  condition: z.string().min(1),
  level: z.number(),
  observedClose: z.number(),
  sessionDate: z.string().date(),
  met: z.boolean(),
  parametersVersion: z.number().int().positive(),
  evidence: z
    .record(z.union([z.number(), z.string(), z.null()]))
    .default({}),
}).strict();
export type TradeCallTrigger = z.infer<typeof TradeCallTriggerSchema>;

export const TradeCallInvalidationSchema = z.object({
  price: z.number(),
  basis: z.string().min(1),
}).strict();
export type TradeCallInvalidation = z.infer<
  typeof TradeCallInvalidationSchema
>;

export const TradeCallSizeCapSchema = z.object({
  name: z.enum([
    "max_single_position_pct",
    "cash_buffer_pct",
    "strategy_allocation_limit_pct",
  ]),
  status: z.enum(["EVALUATED", "UNAVAILABLE"]),
  limitPct: z.number().nullable(),
  maxShares: z.number().int().nonnegative().nullable(),
  applied: z.boolean(),
}).strict();
export type TradeCallSizeCap = z.infer<typeof TradeCallSizeCapSchema>;

export const TradeCallSizeHintSchema = z.object({
  method: z.literal("fixed_fractional_risk"),
  entryPrice: z.number(),
  invalidationPrice: z.number(),
  riskPerShare: z.number(),
  riskPctPerShare: z.number().nullable(),
  riskPerTradePct: z.number(),
  accountEquity: z.number().nullable(),
  riskBudget: z.number().nullable(),
  riskBasedShares: z.number().int().nonnegative().nullable(),
  caps: z.array(TradeCallSizeCapSchema),
  appliedCaps: z.array(z.string()),
  regime: z.string().min(1),
  regimeSizeMultiplier: z.number(),
  shares: z.number().int().nonnegative().nullable(),
  positionValue: z.number().nullable(),
  positionPctOfEquity: z.number().nullable(),
  reasonCodes: z.array(z.string()),
}).strict();
export type TradeCallSizeHint = z.infer<typeof TradeCallSizeHintSchema>;

export const TradeCallEventCheckSchema = z.object({
  status: z.enum(["PASS", "BLOCKED", "NOT_CONFIGURED"]),
  avoidEarningsWindow: z.boolean(),
  source: z.string().min(1).nullable(),
  earningsDatesInWindow: z.array(z.string().date()).default([]),
  reasonCodes: z.array(z.string()),
}).strict();
export type TradeCallEventCheck = z.infer<typeof TradeCallEventCheckSchema>;

export const TradeCallConfidenceCapSchema = z.object({
  label: z.enum(["lower", "medium"]),
  /** @deprecated Always null; the confidence label is the cap. */
  maxScore: z.number().int().min(0).max(100).nullable(),
  reasonCodes: z.array(z.string()),
}).strict();
export type TradeCallConfidenceCap = z.infer<
  typeof TradeCallConfidenceCapSchema
>;

export const TradeCallSchema = z.object({
  runId: z.string().min(1),
  platformAccountId: z.string().min(1),
  ticker: z.string().min(1),
  timeframe: z.literal("swing"),
  status: z.enum(["queued", "running", "completed", "failed"]),
  finalCall: TradeCallFinalCallSchema,
  direction: z.enum(["LONG", "CASH"]).nullable(),
  currentPrice: z.number().nullable(),
  entryZone: TradeCallEntryZoneSchema.nullable(),
  targets: z.array(TradeCallTargetSchema),
  stopLoss: TradeCallStopLossSchema.nullable(),
  riskReward: TradeCallRiskRewardSchema.nullable(),
  /** @deprecated Always null; use confidenceLabel. */
  confidenceScore: z.number().int().min(0).max(100).nullable(),
  /** @deprecated Always null; use rankingColumns. */
  scoreBreakdown: TradeCallScoreBreakdownSchema.nullable(),
  confidenceLabel: TradeCallConfidenceLabelSchema.nullable(),
  riskLabel: TradeCallRiskLabelSchema.nullable(),
  rankingColumns: TradeCallRankingColumnsSchema.nullable(),
  verification: TradeCallVerificationSchema,
  sources: z.array(TradeCallSourceSchema),
  tradeThesis: z.array(z.string()),
  contraryThesis: z.array(z.string()),
  promptActions: z.array(TradeCallPromptActionSchema),
  agentOutputs: z.array(TradeCallRoleRecordSchema),
  asOf: z.string().datetime(),
  createdAt: z.string().datetime(),
  setupType: TradeSetupTypeSchema.nullable().optional(),
  planId: z.string().min(1).nullable().optional(),
  trigger: TradeCallTriggerSchema.nullable().optional(),
  invalidation: TradeCallInvalidationSchema.nullable().optional(),
  sizeHint: TradeCallSizeHintSchema.nullable().optional(),
  eventCheck: TradeCallEventCheckSchema.nullable().optional(),
  validUntil: z.string().date().nullable().optional(),
  missingInputs: z.array(z.string()).default([]),
  confidenceCap: TradeCallConfidenceCapSchema.nullable().optional(),
  regime: z.string().min(1).nullable().optional(),
}).strict();
export type TradeCall = z.infer<typeof TradeCallSchema>;

export const TradePlanSchema = z
  .object({
    id: z.string().min(1),
    platformAccountId: z.string().min(1),
    decisionRunId: z.string().min(1),
    scanRunId: z.string().min(1).nullable(),
    symbol: z.string().min(1),
    setupType: TradeSetupTypeSchema,
    trigger: TradeCallTriggerSchema,
    entryLow: z.number().positive(),
    entryHigh: z.number().positive(),
    invalidationPrice: z.number().positive(),
    invalidationBasis: z.string().min(1),
    targets: z.array(TradeCallTargetSchema),
    sizeHint: TradeCallSizeHintSchema,
    eventCheck: z.enum(["PASS", "BLOCKED", "NOT_CONFIGURED"]),
    state: TradePlanStateSchema,
    validUntil: z.string().date(),
    parametersVersion: z.number().int().positive(),
    createdAt: z.string().datetime(),
    updatedAt: z.string().datetime(),
  })
  .strict();
export type TradePlan = z.infer<typeof TradePlanSchema>;

export const TradePlanEventSchema = z
  .object({
    id: z.string().min(1),
    planId: z.string().min(1),
    platformAccountId: z.string().min(1),
    fromState: TradePlanStateSchema.nullable(),
    toState: TradePlanStateSchema,
    reasonCode: z.string().min(1),
    observedPrice: z.number().positive().nullable(),
    observedAt: z.string().datetime(),
  })
  .strict();
export type TradePlanEvent = z.infer<typeof TradePlanEventSchema>;

export const TradeCallQueuedSchema = z.object({
  runId: z.string().min(1),
  platformAccountId: z.string().min(1),
  ticker: z.string().min(1),
  timeframe: z.literal("swing"),
  status: z.literal("queued"),
  jobId: z.string().min(1),
  queueName: z.string().min(1),
  requestKey: z.string().min(1),
  traceId: z.string().min(1),
  createdAt: z.string().datetime(),
});
export type TradeCallQueued = z.infer<typeof TradeCallQueuedSchema>;

export const TradeCallCreateResponseSchema = z.union([
  TradeCallSchema,
  TradeCallQueuedSchema,
]);
export type TradeCallCreateResponse = z.infer<
  typeof TradeCallCreateResponseSchema
>;

export const MarketRegimeSchema = z.enum([
  "risk_on",
  "neutral",
  "risk_off",
  "not_configured",
]);
export type MarketRegime = z.infer<typeof MarketRegimeSchema>;

export const ScanExclusionCodeSchema = z.enum([
  "STALE_DATA",
  "PRICE_BELOW_MIN",
  "LIQUIDITY_BELOW_MIN",
  "INSUFFICIENT_HISTORY",
  "VOLATILITY_OUT_OF_RANGE",
  "NO_SETUP",
  "EXTENDED",
  "REGIME_RISK_OFF",
]);
export type ScanExclusionCode = z.infer<typeof ScanExclusionCodeSchema>;

export const ScanRunStatusSchema = z.enum([
  "queued",
  "running",
  "completed",
  "failed",
]);
export type ScanRunStatus = z.infer<typeof ScanRunStatusSchema>;

export const CreateScanRequestSchema = z
  .object({
    sessionDate: z.string().date().optional(),
    universeId: z.literal("platform_default").default("platform_default"),
    maxFinalists: z.number().int().min(1).max(25).default(10),
    filterOverrides: z
      .object({
        minClose: z.number().min(10).max(100_000).finite().optional(),
        minAvgDollarVolume20: z.number().min(0).max(1e13).finite().optional(),
        minAtrPct: z.number().min(1).max(8).finite().optional(),
        maxAtrPct: z.number().min(1).max(8).finite().optional(),
      })
      .strict()
      .refine(
        ({ minAtrPct, maxAtrPct }) => (minAtrPct ?? 1) <= (maxAtrPct ?? 8),
        { message: "minAtrPct must not exceed maxAtrPct" },
      )
      .optional(),
  })
  .strict();
export type CreateScanRequest = z.infer<typeof CreateScanRequestSchema>;

/** Ranking columns in sort order; no composite score. */
export const ScanCandidateSchema = z
  .object({
    rank: z.number().int().positive(),
    symbol: z.string().min(1),
    setupPresent: z.boolean(),
    setupType: TradeSetupTypeSchema,
    rsSpy60: z.number().nullable(),
    rsSpy60Percentile: z.number().min(0).max(100).nullable(),
    rewardRiskToT1: z.number().nullable(),
    atrPct: z.number(),
    avgDollarVolume20: z.number(),
    eventFlag: z.enum(["NONE", "NOT_CONFIGURED", "EARNINGS_IN_WINDOW"]),
    close: z.number(),
    entryLow: z.number(),
    entryHigh: z.number(),
    invalidationPrice: z.number(),
    feed: z.string().min(1),
    liquidityBasis: z.string().min(1),
  })
  .strict();
export type ScanCandidate = z.infer<typeof ScanCandidateSchema>;

export const ScanExclusionSchema = z
  .object({
    symbol: z.string().min(1),
    reasonCode: ScanExclusionCodeSchema,
    detail: z.string().nullable().optional(),
    value: z.union([z.number(), z.string(), z.null()]).optional(),
  })
  .strict();
export type ScanExclusion = z.infer<typeof ScanExclusionSchema>;

export const ScanFanOutSchema = z
  .object({
    symbol: z.string().min(1),
    status: z.enum(["enqueued", "duplicate", "skipped"]),
    reasonCode: z.string().min(1).nullable().optional(),
    runId: z.string().min(1).nullable().optional(),
    jobId: z.string().min(1).nullable().optional(),
    requestKey: z.string().min(1).nullable().optional(),
  })
  .strict();
export type ScanFanOut = z.infer<typeof ScanFanOutSchema>;

export const ScanRunSchema = z
  .object({
    scanRunId: z.string().min(1),
    platformAccountId: z.string().min(1),
    sessionDate: z.string().date(),
    universeId: z.string().min(1),
    universeSize: z.number().int().nonnegative().nullable(),
    universeSources: z.record(z.unknown()),
    feed: z.string().min(1).nullable(),
    regime: MarketRegimeSchema.nullable(),
    regimeInputsHash: z.string().min(1).nullable(),
    maxFinalists: z.number().int().min(1).max(25),
    filterOverrides: z.record(z.number()),
    filters: z.record(z.unknown()),
    matchCount: z.number().int().nonnegative().nullable(),
    exclusions: z.array(ScanExclusionSchema),
    candidates: z.array(ScanCandidateSchema),
    finalists: z.array(z.string().min(1)),
    fanOut: z.array(ScanFanOutSchema),
    status: ScanRunStatusSchema,
    errorCode: z.string().min(1).nullable(),
    startedAt: z.string().datetime().nullable(),
    completedAt: z.string().datetime().nullable(),
    createdAt: z.string().datetime(),
  })
  .strict();
export type ScanRun = z.infer<typeof ScanRunSchema>;

export const ScanRunQueuedSchema = z
  .object({
    scanRunId: z.string().min(1),
    platformAccountId: z.string().min(1),
    sessionDate: z.string().date(),
    universeId: z.string().min(1),
    maxFinalists: z.number().int().min(1).max(25),
    filterOverrides: z.record(z.number()),
    status: ScanRunStatusSchema,
    jobId: z.string().min(1),
    queueName: z.string().min(1),
    requestKey: z.string().min(1),
    traceId: z.string().min(1),
    createdAt: z.string().datetime(),
  })
  .strict();
export type ScanRunQueued = z.infer<typeof ScanRunQueuedSchema>;

export const PLAN_OUTCOME_MINIMUM_SAMPLE = 50;

export const PlanOutcomeTypeSchema = z.enum([
  "t1_hit",
  "t2_hit",
  "stopped",
  "expired",
  "abandoned",
]);
export type PlanOutcomeType = z.infer<typeof PlanOutcomeTypeSchema>;

export const CalibrationSourceSchema = z.enum(["live", "backtest"]);
export type CalibrationSource = z.infer<typeof CalibrationSourceSchema>;

export const PlanOutcomeRunRequestSchema = z
  .object({
    sessionDate: z.string().date().nullable().optional(),
  })
  .strict();
export type PlanOutcomeRunRequest = z.infer<typeof PlanOutcomeRunRequestSchema>;

export const PlanOutcomeRunQueuedSchema = z
  .object({
    runId: z.string().min(1),
    platformAccountId: z.string().min(1),
    status: z.literal("queued"),
    sessionDate: z.string().date().nullable(),
    jobId: z.string().min(1),
    queueName: z.string().min(1),
    requestKey: z.string().min(1),
    traceId: z.string().min(1),
    createdAt: z.string().datetime(),
  })
  .strict();
export type PlanOutcomeRunQueued = z.infer<typeof PlanOutcomeRunQueuedSchema>;

export const SetupCalibrationSchema = z
  .object({
    source: CalibrationSourceSchema,
    setupType: TradeSetupTypeSchema,
    regimeAtEntry: z.string().min(1),
    parametersVersion: z.number().int().positive(),
    n: z.number().int().positive(),
    enteredN: z.number().int().nonnegative(),
    fillRate: z.number().min(0).max(1),
    t1BeforeStopRate: z.number().min(0).max(1),
    stopRate: z.number().min(0).max(1),
    expiredUnfilledRate: z.number().min(0).max(1),
    horizonExpiryRate: z.number().min(0).max(1),
    abandonedRate: z.number().min(0).max(1),
    medianMfePct: z.number().nullable(),
    medianMaePct: z.number().nullable(),
    medianMfeR: z.number().nullable(),
    medianMaeR: z.number().nullable(),
    outcomeCounts: z.record(PlanOutcomeTypeSchema, z.number().int().nonnegative()),
    windowDays: z.number().int().positive().nullable(),
    windowStart: z.string().date().nullable(),
    windowEnd: z.string().date().nullable(),
    backtestReference: z.record(z.unknown()).nullable(),
    computedAt: z.string().datetime(),
    meetsMinimumSample: z.boolean(),
    display: z.string().min(1).nullable(),
  })
  .strict()
  .refine(
    ({ meetsMinimumSample, enteredN }) =>
      meetsMinimumSample === (enteredN >= PLAN_OUTCOME_MINIMUM_SAMPLE),
    { message: "meetsMinimumSample must match the minimum sample based on enteredN" },
  )
  .refine(({ meetsMinimumSample, display }) => meetsMinimumSample || !display, {
    message: "A rate is displayed only at the minimum sample",
  })
  .refine(
    ({ source, backtestReference }) =>
      (source === "backtest") === (backtestReference !== null),
    { message: "Only backtest rows carry a backtest reference" },
  );
export type SetupCalibration = z.infer<typeof SetupCalibrationSchema>;

export const SetupCalibrationBacktestPriorReasonSchema = z.enum([
  "BACKTEST_EXECUTOR_NOT_CONFIGURED",
  "BACKTEST_SAMPLE_BELOW_MINIMUM",
]);
export type SetupCalibrationBacktestPriorReason = z.infer<
  typeof SetupCalibrationBacktestPriorReasonSchema
>;

export const SetupCalibrationListSchema = z
  .object({
    platformAccountId: z.string().min(1),
    minimumSample: z.literal(PLAN_OUTCOME_MINIMUM_SAMPLE),
    backtestPrior: z.enum(["AVAILABLE", "NOT_CONFIGURED"]),
    backtestPriorReason: SetupCalibrationBacktestPriorReasonSchema.nullable(),
    plansSkippedByReason: z.record(z.string().min(1), z.number().int().nonnegative()),
    rows: z.array(SetupCalibrationSchema),
  })
  .strict()
  .refine(
    ({ backtestPrior, backtestPriorReason }) =>
      (backtestPrior === "AVAILABLE") === (backtestPriorReason === null),
    {
      message:
        "backtestPriorReason must be set only when backtestPrior is NOT_CONFIGURED",
    },
  );
export type SetupCalibrationList = z.infer<typeof SetupCalibrationListSchema>;

export const TradeCallHitRateSchema = z
  .object({
    label: z.literal("T1 before stop"),
    rate: z.number().min(0).max(1),
    ratePct: z.number().int().min(0).max(100),
    n: z.number().int().min(PLAN_OUTCOME_MINIMUM_SAMPLE),
    source: CalibrationSourceSchema,
    setupType: TradeSetupTypeSchema,
    regime: z.string().min(1),
    parametersVersion: z.number().int().positive(),
    windowStart: z.string().date().nullable(),
    windowEnd: z.string().date().nullable(),
    display: z.string().min(1),
  })
  .strict();
export type TradeCallHitRate = z.infer<typeof TradeCallHitRateSchema>;

export const JobStatusSchema = z.enum([
  "queued",
  "running",
  "completed",
  "failed",
  "cancelled",
]);
export type JobStatus = z.infer<typeof JobStatusSchema>;

export const JobSummarySchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  name: z.string().min(1),
  status: JobStatusSchema,
  updatedAt: z.string().datetime(),
  progressPct: z.number().int().min(0).max(100).default(0),
  logLines: z.array(z.string()).default([]),
  resultSummary: z.record(z.string()).default({}),
}).strict();
export type JobSummary = z.infer<typeof JobSummarySchema>;

export const JobDetailSchema = JobSummarySchema.extend({
  result: z.record(z.unknown()).default({}),
}).strict();
export type JobDetail = z.infer<typeof JobDetailSchema>;

export const AutomationDeploymentModeSchema = z.enum([
  "supervised",
  "automatic",
]);
export type AutomationDeploymentMode = z.infer<
  typeof AutomationDeploymentModeSchema
>;

export const AutomationDeploymentEnvironmentSchema = z.enum(["paper", "live"]);
export type AutomationDeploymentEnvironment = z.infer<
  typeof AutomationDeploymentEnvironmentSchema
>;

export const AutomationCycleStatusSchema = z.enum([
  "queued",
  "running",
  "completed",
  "failed",
  "skipped",
]);
export type AutomationCycleStatus = z.infer<typeof AutomationCycleStatusSchema>;

export const AutomationCycleSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  automationDeploymentId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  environment: AutomationDeploymentEnvironmentSchema,
  mode: AutomationDeploymentModeSchema,
  schedule: z.string().min(1),
  tickWindow: z.string().min(1),
  idempotencyKey: z.string().min(1),
  status: AutomationCycleStatusSchema,
  attempt: z.number().int().nonnegative(),
  inputSnapshot: z.record(z.unknown()).default({}),
  decision: z.record(z.unknown()).default({}),
  action: z.record(z.unknown()).default({}),
  result: z.record(z.unknown()).default({}),
  queuedAt: z.string().datetime(),
  startedAt: z.string().datetime().nullable(),
  completedAt: z.string().datetime().nullable(),
  updatedAt: z.string().datetime(),
});
export type AutomationCycle = z.infer<typeof AutomationCycleSchema>;

export const AutomationCyclePageSchema = z.object({
  items: z.array(AutomationCycleSchema),
  nextCursor: z.string().min(1).nullable(),
  hasMore: z.boolean(),
});
export type AutomationCyclePage = z.infer<typeof AutomationCyclePageSchema>;

export const AutomationDeploymentStatusSchema = z.enum([
  "running",
  "paused",
  "ready",
]);
export type AutomationDeploymentStatus = z.infer<
  typeof AutomationDeploymentStatusSchema
>;

const DeploymentDecimalStringSchema = z
  .string()
  .regex(/^\$?(?:0|[1-9]\d{0,2}(?:,\d{3})*|[1-9]\d*)(?:\.\d+)?$/);
const DeploymentDateTimeSchema = z.string().datetime({ offset: true });

export const AutomationDeploymentCapsSchema = z
  .object({
    maxNotionalPerOrder: z.number().positive().finite(),
    maxDailyNotional: z.number().positive().finite(),
    maxDailyOrders: z.number().int().positive().finite(),
  })
  .strict();
export type AutomationDeploymentCaps = z.infer<
  typeof AutomationDeploymentCapsSchema
>;

export const AutomationDeploymentPaperOrderSchema = z.object({
  clientOrderId: z.string().min(1),
  symbol: z.string().min(1).default("UNKNOWN"),
  side: z.enum(["buy", "sell"]),
  notional: DeploymentDecimalStringSchema,
  status: z.enum([
    "accepted",
    "filled",
    "partially_filled",
    "rejected",
    "cancelled",
  ]),
  filledQuantity: DeploymentDecimalStringSchema,
  averageFillPrice: DeploymentDecimalStringSchema.nullable(),
  approverUserId: z.string().min(1),
  submittedAt: DeploymentDateTimeSchema,
  reconciledAt: DeploymentDateTimeSchema.nullable(),
  paperOrderId: z.string().min(1).default("UNKNOWN"),
  strategyId: z.string().min(1).default("UNKNOWN"),
  strategyVersionId: z.string().min(1).default("UNKNOWN"),
  automationDeploymentId: z.string().nullable().default(null),
  decisionId: z.string().min(1).default("UNKNOWN"),
  previewId: z.string().min(1).default("UNKNOWN"),
  confidenceId: z.string().min(1).default("UNKNOWN"),
  connectedFinancialAccountId: z.string().min(1).default("UNKNOWN"),
  providerRequestMetadata: z.array(ProviderRequestMetadataSchema).default([]),
}).strict();
export type AutomationDeploymentPaperOrder = z.infer<
  typeof AutomationDeploymentPaperOrderSchema
>;

export const CreateAutomationDeploymentRequestSchema = z.object({
  strategyPolicyVersion: z.number().int().positive().nullable().optional(),
  strategyVersionId: z.string().min(1),
  strategyName: z.string().min(1),
  strategyVersion: z.string().min(1).default("v1"),
  connectedAccountName: z.string().min(1).default("Lab Alpaca Paper"),
  connectedFinancialAccountId: z.string().min(1).nullable().optional(),
  allocation: z.string().min(1).default("$50,000"),
  environment: AutomationDeploymentEnvironmentSchema.default("paper"),
  mode: AutomationDeploymentModeSchema.default("supervised"),
  schedule: z.string().min(1).default("manual"),
  status: AutomationDeploymentStatusSchema.default("ready"),
  caps: AutomationDeploymentCapsSchema.default({
    maxNotionalPerOrder: 20_000,
    maxDailyNotional: 20_000,
    maxDailyOrders: 1,
  }),
});
export type CreateAutomationDeploymentRequest = z.infer<
  typeof CreateAutomationDeploymentRequestSchema
>;

export const AutomationDeploymentSummarySchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  strategyPolicyVersion: z.number().int().positive().nullable().default(null),
  strategyDrawdownPct: z.number().min(0).max(100).nullable().default(null),
  strategyName: z.string().min(1),
  strategyVersion: z.string().min(1),
  connectedAccountName: z.string().min(1),
  connectedFinancialAccountId: z.string().min(1).nullable().default(null),
  allocation: z.string().min(1),
  environment: AutomationDeploymentEnvironmentSchema,
  mode: AutomationDeploymentModeSchema,
  schedule: z.string().min(1),
  status: AutomationDeploymentStatusSchema,
  caps: AutomationDeploymentCapsSchema,
  approvedByUserId: z.string().min(1).nullable().default(null),
  drift: z.string().min(1),
  lastRun: z.string().min(1),
  nextRun: z.string().min(1),
  previewStatus: z.enum(["approved", "rejected"]),
  previewSide: z.enum(["buy", "sell", "none"]),
  estimatedCashImpact: z.string().min(1),
  projectedCashAllocation: z.string().min(1),
  gateSummary: z.string().min(1),
  rejectionReasons: z.array(z.string()),
  paperOrders: z.array(AutomationDeploymentPaperOrderSchema),
}).strict();
export type AutomationDeploymentSummary = z.infer<
  typeof AutomationDeploymentSummarySchema
>;

export const CreateBacktestRequestSchema = z.object({
  strategyVersionId: z.string().min(1),
  symbol: z.string().min(1).max(10),
  startDate: z.string().date(),
  endDate: z.string().date(),
  initialCapital: z.number().positive(),
  benchmarkSymbol: z.string().min(1).max(10).default("SPY"),
  timeframe: z.enum(["1Day", "1Hour"]).default("1Day"),
  adjustment: z.enum(["raw", "split", "dividend", "all"]).default("all"),
  feesPct: z.number().min(0).max(100).default(0),
  slippagePct: z.number().min(0).max(100).default(0),
});
export type CreateBacktestRequest = z.infer<
  typeof CreateBacktestRequestSchema
>;

export const BacktestDecisionCountsSchema = z.object({
  buy: z.number().int().nonnegative(),
  holdStock: z.number().int().nonnegative(),
  sell: z.number().int().nonnegative(),
  holdCash: z.number().int().nonnegative(),
  rebalance: z.number().int().nonnegative(),
  pause: z.number().int().nonnegative(),
});
export type BacktestDecisionCounts = z.infer<
  typeof BacktestDecisionCountsSchema
>;

export const BacktestMarketDataBarSchema = z.object({
  symbol: z.string().min(1),
  timestamp: z.string().datetime(),
  open: z.number().nullable(),
  high: z.number().nullable(),
  low: z.number().nullable(),
  close: z.number(),
  volume: z.number().int().nonnegative().default(0),
});
export type BacktestMarketDataBar = z.infer<
  typeof BacktestMarketDataBarSchema
>;

export const BacktestMarketDataSeriesSchema = z.object({
  symbol: z.string().min(1),
  bars: z.array(BacktestMarketDataBarSchema),
  requestMetadata: AlpacaRequestMetadataSchema,
});
export type BacktestMarketDataSeries = z.infer<
  typeof BacktestMarketDataSeriesSchema
>;

export const BacktestMarketDataSnapshotSchema = z.object({
  snapshotId: z.string().min(1),
  provider: z.literal("ALPACA"),
  providerEnvironment: z.enum(["paper", "real"]),
  timeframe: z.enum(["1Day", "1Hour"]),
  adjustment: z.enum(["raw", "split", "dividend", "all"]),
  startDate: z.string().date(),
  endDate: z.string().date(),
  series: z.array(BacktestMarketDataSeriesSchema),
  contentHash: z.string().length(64),
  capturedAt: z.string().datetime(),
  retentionDays: z.number().int().positive(),
});
export type BacktestMarketDataSnapshot = z.infer<
  typeof BacktestMarketDataSnapshotSchema
>;

export const BacktestResultSchema = z.object({
  backtestId: z.string().min(1),
  platformAccountId: z.string().min(1),
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  strategyName: z.string().min(1),
  strategyType: z.literal("single_stock_vs_cash"),
  symbol: z.string().min(1),
  benchmarkSymbol: z.string().min(1),
  startDate: z.string().date(),
  endDate: z.string().date(),
  timeframe: z.enum(["1Day", "1Hour"]),
  adjustment: z.enum(["raw", "split", "dividend", "all"]),
  status: JobStatusSchema,
  inputHash: z.string().min(1),
  initialCapital: z.number().positive(),
  totalReturnPct: z.number(),
  annualizedReturnPct: z.number(),
  benchmarkReturnPct: z.number().nullable().default(null),
  benchmarkDeltaPct: z.number().nullable().default(null),
  maxDrawdownPct: z.number().max(0),
  turnoverPct: z.number().nonnegative(),
  timeInStockPct: z.number().min(0).max(100),
  timeInCashPct: z.number().min(0).max(100),
  decisionCounts: BacktestDecisionCountsSchema,
  barCount: z.number().int().nonnegative(),
  missingDataFlags: z.array(z.string()),
  requestMetadata: AlpacaRequestMetadataSchema,
  marketDataSnapshot: BacktestMarketDataSnapshotSchema.nullable().default(null),
  warnings: z.array(z.string()),
  startedAt: z.string().datetime(),
  completedAt: z.string().datetime().nullable(),
  universeSymbols: z.array(z.string().min(1)).default([]),
  targetStockAllocationPct: z.number().min(0).max(100).default(95),
  strategyDefinition: z.record(z.unknown()).default({}),
  feesPct: z.number().min(0).max(100).default(0),
  slippagePct: z.number().min(0).max(100).default(0),
  volatilityPct: z.number().default(0),
  assumptions: z.array(z.string()).default([]),
  limitations: z.array(z.string()).default([]),
  failureCases: z.array(z.string()).default([]),
});
export type BacktestResult = z.infer<typeof BacktestResultSchema>;

export const EvaluationMetricSnapshotSchema = z.object({
  totalReturnPct: z.number(),
  annualizedReturnPct: z.number(),
  maxDrawdownPct: z.number().max(0),
  turnoverPct: z.number().nonnegative(),
  timeInStockPct: z.number().min(0).max(100),
  timeInCashPct: z.number().min(0).max(100),
  barCount: z.number().int().nonnegative(),
  tradeCount: z.number().int().nonnegative(),
  benchmarkReturnPct: z.number().nullable().default(null),
  confidenceScore: z.null().default(null),
  missingDataFlags: z.array(z.string()).default([]),
});
export type EvaluationMetricSnapshot = z.infer<
  typeof EvaluationMetricSnapshotSchema
>;

export const CreateEvaluationScorecardRequestSchema = z.object({
  backtestRunId: z.string().min(1).nullable().default(null),
  optimizationRunId: z.string().min(1).nullable().default(null),
  metrics: EvaluationMetricSnapshotSchema,
  reviewerDecision: z.enum(["approved", "needs_changes", "rejected"]),
  reviewerNotes: z.string().max(500).nullable().default(null),
  paperModeRequired: z.boolean().default(true),
});
export type CreateEvaluationScorecardRequest = z.infer<
  typeof CreateEvaluationScorecardRequestSchema
>;

export const EvaluationGateSchema = z.object({
  section: z.enum([
    "backtest_evidence",
    "backtest_quality",
    "risk_policy",
    "turnover_cost",
    "data_sufficiency",
    "trade_sufficiency",
    "benchmark_comparison",
    "ai_confidence",
    "human_review",
    "paper_mode",
  ]),
  status: z.enum(["pass", "watch", "fail"]),
  reasonCodes: z.array(z.string()),
  metric: z.string().nullable().default(null),
  actualValue: z.union([z.number(), z.boolean()]).nullable().default(null),
  threshold: z.string().nullable().default(null),
});
export type EvaluationGate = z.infer<typeof EvaluationGateSchema>;

export const EvaluationReviewerDecisionSchema = z.object({
  decision: z.enum(["approved", "needs_changes", "rejected"]),
  decidedByUserId: z.string().min(1),
  notes: z.string().nullable(),
  decidedAt: z.string().datetime(),
});
export type EvaluationReviewerDecision = z.infer<
  typeof EvaluationReviewerDecisionSchema
>;

export const EvaluationScorecardSchema = z.object({
  evaluationId: z.string().min(1),
  platformAccountId: z.string().min(1),
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  backtestRunId: z.string().min(1).nullable(),
  optimizationRunId: z.string().min(1).nullable(),
  score: z.number().min(0).max(100),
  verdict: z.enum(["pass", "watch", "fail"]),
  gates: z.array(EvaluationGateSchema),
  reviewerDecision: EvaluationReviewerDecisionSchema,
  scorecard: z.record(z.unknown()),
  createdAt: z.string().datetime(),
});
export type EvaluationScorecard = z.infer<typeof EvaluationScorecardSchema>;

export const StrategyComparisonSortSchema = z.enum([
  "totalReturnPct",
  "maxDrawdownPct",
  "turnoverPct",
  "timeInCashPct",
]);
export type StrategyComparisonSort = z.infer<
  typeof StrategyComparisonSortSchema
>;

export const StrategyComparisonItemSchema = z.object({
  rank: z.number().int().positive(),
  platformAccountId: z.string().min(1),
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  strategyName: z.string().min(1),
  backtestId: z.string().min(1),
  symbol: z.string().min(1),
  status: JobStatusSchema,
  totalReturnPct: z.number(),
  annualizedReturnPct: z.number(),
  maxDrawdownPct: z.number().max(0),
  turnoverPct: z.number().nonnegative(),
  timeInCashPct: z.number().min(0).max(100),
  confidenceScore: z.number().int().min(0).max(100).nullable(),
  confidenceLabel: ConfidenceLabelSchema.nullable(),
  warnings: z.array(z.string()),
  inputHash: z.string().min(1),
});
export type StrategyComparisonItem = z.infer<
  typeof StrategyComparisonItemSchema
>;

export const OrderPreviewSideSchema = z.enum(["buy", "sell"]);
export type OrderPreviewSide = z.infer<typeof OrderPreviewSideSchema>;

export const OrderPreviewGateSchema = z.object({
  gate: z.enum([
    "decision",
    "confidence",
    "portfolio",
    "account",
    "cash",
    "asset",
    "risk",
  ]),
  status: z.enum(["passed", "blocked", "skipped"]),
  reasonCodes: z.array(z.string()),
}).strict();
export type OrderPreviewGate = z.infer<typeof OrderPreviewGateSchema>;

export const RiskPolicySchema = z.object({
  platformAccountId: z.string().min(1),
  noMargin: z.boolean(),
  noShorting: z.boolean(),
  noOptions: z.boolean(),
  paperOnly: z.boolean(),
  cashBufferPct: z.number().min(0).max(100),
  maxSinglePositionPct: z.number().min(0).max(100),
  maxStrategyAllocationPct: z.number().min(0).max(10),
  maxStrategyDrawdownPct: z.number().min(0).max(30),
  dataFreshnessToleranceMinutes: z.number().int().nonnegative(),
  confidenceThreshold: z.number().int().min(0).max(100),
});
export type RiskPolicy = z.infer<typeof RiskPolicySchema>;

export const RiskCheckSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  scope: z.enum(["account", "aggregate"]),
  gate: z.enum([
    "decision",
    "confidence",
    "portfolio",
    "account",
    "cash",
    "asset",
    "strategy_allocation",
    "strategy_drawdown",
  ]),
  status: z.enum(["passed", "blocked"]),
  objectType: z.string().min(1),
  objectId: z.string().min(1),
  reasonCodes: z.array(z.string()),
  evaluatedAt: z.string().datetime(),
  strategyId: z.string().min(1).nullable().optional(),
  connectedFinancialAccountId: z.string().min(1).nullable().optional(),
  currentValue: z.number().nullable().optional(),
  limitValue: z.number().nullable().optional(),
  remainingBudget: z.number().nullable().optional(),
  unit: z.enum(["percent", "currency"]).nullable().optional(),
  overrideId: z.string().min(1).nullable().optional(),
});
export type RiskCheck = z.infer<typeof RiskCheckSchema>;

export const RiskOverrideSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  strategyId: z.string().min(1),
  connectedFinancialAccountId: z.string().min(1).nullable(),
  scope: z.enum(["allocation", "drawdown", "both"]),
  actorUserId: z.string().min(1),
  reason: z.string().min(1),
  expiresAt: z.string().datetime(),
  createdAt: z.string().datetime(),
  status: z.enum(["active", "expired"]),
});
export type RiskOverride = z.infer<typeof RiskOverrideSchema>;

export const CreateRiskOverrideRequestSchema = z.object({
  strategyId: z.string().min(1),
  connectedFinancialAccountId: z.string().min(1).nullable().optional(),
  scope: z.enum(["allocation", "drawdown", "both"]).default("both"),
  reason: z.string().min(1).max(500),
  expiresAt: z.string().min(1),
});
export type CreateRiskOverrideRequest = z.infer<
  typeof CreateRiskOverrideRequestSchema
>;

export const OrderPreviewAllocationSchema = z.object({
  symbol: z.string().min(1),
  currentAllocationPct: z.number().min(0).max(100),
  projectedAllocationPct: z.number().min(0).max(100),
  targetAllocationPct: z.number().min(0).max(100),
}).strict();
export type OrderPreviewAllocation = z.infer<
  typeof OrderPreviewAllocationSchema
>;

export const PaperOrderPreviewSchema = z.object({
  previewId: z.string().min(1),
  platformAccountId: z.string().min(1),
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  strategyPolicyVersion: z.number().int().positive().nullable().optional(),
  policyTarget: z
    .object({
      value: z.number().nonnegative().nullable(),
      rangeMin: z.number().nonnegative().nullable(),
      rangeMax: z.number().nonnegative().nullable(),
    })
    .nullable()
    .optional(),
  policyExitPlan: z.array(z.string()).default([]),
  decisionId: z.string().min(1),
  confidenceId: z.string().min(1).nullable(),
  connectedFinancialAccountId: z.string().min(1),
  symbol: z.string().min(1),
  side: OrderPreviewSideSchema.nullable(),
  status: z.enum(["approved", "rejected"]),
  estimatedNotional: z.number().nonnegative(),
  estimatedCashImpact: z.number(),
  projectedCashBalance: z.number(),
  projectedCashAllocationPct: z.number().min(0).max(100),
  projectedAllocation: OrderPreviewAllocationSchema,
  gates: z.array(OrderPreviewGateSchema),
  rejectionReasons: z.array(z.string()),
  policyVersion: z.number().int().positive().nullable().optional(),
  policyEvaluatedInputs: z.record(z.unknown()).nullable().optional(),
  policyAuditEvidence: z
    .array(z.record(z.unknown()))
    .nullable()
    .optional(),
  policyEvidenceFingerprint: z.string().min(1).nullable().optional(),
  submitted: z.literal(false),
  createdAt: z.string().datetime(),
});
export type PaperOrderPreview = z.infer<typeof PaperOrderPreviewSchema>;

export const PaperOrderApprovalRequestSchema = z.object({
  previewId: z.string().min(1),
  approverUserId: z.string().min(1),
  approvedAt: z.string().datetime({ offset: true }),
});
export type PaperOrderApprovalRequest = z.infer<
  typeof PaperOrderApprovalRequestSchema
>;

export const PaperOrderApprovalSchema = z.object({
  approvalId: z.string().min(1),
  approverUserId: z.string().min(1),
  approvedAt: z.string().datetime({ offset: true }),
}).strict();
export type PaperOrderApproval = z.infer<typeof PaperOrderApprovalSchema>;

export const PaperOrderFillSchema = z.object({
  filledQuantity: z.number().nonnegative(),
  averageFillPrice: z.number().positive().nullable(),
  filledAt: z.string().datetime().nullable(),
}).strict();
export type PaperOrderFill = z.infer<typeof PaperOrderFillSchema>;

export const PaperOrderActionRecordSchema = z.object({
  action: z.enum(["cancel", "replace"]),
  idempotencyKey: z.string().min(1),
  resultPaperOrderId: z.string().min(1),
  symbol: z.string().nullable().default(null),
  side: z.enum(["buy", "sell"]).nullable().default(null),
  notional: z.number().positive().nullable().default(null),
  reason: z.string().nullable().default(null),
  phase: z.enum(["started", "completed"]).default("completed"),
  completedAt: z.string().datetime().nullable().default(null),
}).strict();
export type PaperOrderActionRecord = z.infer<typeof PaperOrderActionRecordSchema>;

export const PaperOrderRecoveryActionRecordSchema = z.object({
  action: z.enum(["retry", "confirm", "cancel", "resolve"]),
  idempotencyKey: z.string().min(1),
  phase: z.enum(["started", "completed", "failed"]).default("completed"),
  reason: z.string().nullable().default(null),
  reasonCodes: z.array(z.string()).default([]),
  sourceId: z.string().nullable().default(null),
  sourceTimestamp: z.string().nullable().default(null),
  occurredAt: z.string().datetime(),
}).strict();
export type PaperOrderRecoveryActionRecord = z.infer<
  typeof PaperOrderRecoveryActionRecordSchema
>;

export const PaperOrderRecoverySchema = z.object({
  recoveryId: z.string().min(1),
  platformAccountId: z.string().min(1),
  paperOrderId: z.string().min(1),
  clientOrderId: z.string().min(1),
  providerOrderId: z.string().nullable(),
  submittedAt: z.string().datetime(),
  status: z.enum(["open", "confirmed", "cancelled", "resolved"]),
  providerStatus: z.enum([
    "accepted",
    "filled",
    "partially_filled",
    "rejected",
    "cancelled",
  ]),
  failureReason: z.string().min(1),
  sourceId: z.string().min(1),
  sourceTimestamp: z.string().datetime(),
  reasonCodes: z.array(z.string()).default([]),
  actionHistory: z.array(PaperOrderRecoveryActionRecordSchema).default([]),
  createdAt: z.string().datetime(),
  updatedAt: z.string().datetime(),
  resolvedAt: z.string().datetime().nullable().default(null),
  resolvedBy: z.string().nullable().default(null),
}).strict();
export type PaperOrderRecovery = z.infer<typeof PaperOrderRecoverySchema>;

export const PaperOrderStatusSchema = z.enum([
  "accepted",
  "filled",
  "partially_filled",
  "rejected",
  "cancelled",
]);
export type PaperOrderStatus = z.infer<typeof PaperOrderStatusSchema>;

export const PaperOrderSideSchema = z.enum(["buy", "sell"]);
export type PaperOrderSide = z.infer<typeof PaperOrderSideSchema>;

export const PaperOrderSchema = z.object({
  paperOrderId: z.string().min(1),
  clientOrderId: z.string().min(1),
  providerOrderId: z.string().min(1).nullable(),
  platformAccountId: z.string().min(1),
  strategyId: z.string().min(1),
  strategyVersionId: z.string().min(1),
  automationDeploymentId: z.string().nullable().default(null),
  decisionId: z.string().min(1),
  previewId: z.string().min(1),
  confidenceId: z.string().min(1),
  connectedFinancialAccountId: z.string().min(1),
  symbol: z.string().min(1),
  side: PaperOrderSideSchema,
  notional: z.number().nonnegative(),
  fees: z.number().nonnegative().nullable().default(null),
  status: PaperOrderStatusSchema,
  filled: PaperOrderFillSchema,
  riskCheckStatus: z.literal("passed"),
  gateSummary: z.array(OrderPreviewGateSchema),
  approval: PaperOrderApprovalSchema,
  providerRequestMetadata: z.array(ProviderRequestMetadataSchema),
  submittedAt: z.string().datetime(),
  reconciledAt: z.string().datetime().nullable(),
  orderSource: z.enum(["strategy_deployment", "manual_action"]).default("strategy_deployment"),
  manualActionId: z.string().nullable().default(null),
  manualReason: z.string().nullable().default(null),
  actionHistory: z.array(PaperOrderActionRecordSchema).default([]),
}).strict();
export type PaperOrder = z.infer<typeof PaperOrderSchema>;

export const ManualPaperOrderRequestSchema = z.object({
  environment: z.enum(["paper", "live"]).default("paper"),
  connectedFinancialAccountId: z.string().min(1),
  symbol: z.string().min(1).max(12),
  side: PaperOrderSideSchema,
  notional: z.number().positive(),
  reason: z.string().min(1).max(500),
  confirmed: z.literal(true),
  idempotencyKey: z.string().min(1).max(128),
});
export type ManualPaperOrderRequest = z.infer<typeof ManualPaperOrderRequestSchema>;

export const PaperOrderActionRequestSchema = z.object({
  reason: z.string().min(1).max(500),
  confirmed: z.literal(true),
  idempotencyKey: z.string().min(1).max(128),
});
export type PaperOrderActionRequest = z.infer<typeof PaperOrderActionRequestSchema>;

export const PaperOrderReplaceRequestSchema = z.object({
  symbol: z.string().min(1).max(12),
  side: PaperOrderSideSchema,
  notional: z.number().positive(),
  reason: z.string().min(1).max(500),
  confirmed: z.literal(true),
  idempotencyKey: z.string().min(1).max(128),
});
export type PaperOrderReplaceRequest = z.infer<typeof PaperOrderReplaceRequestSchema>;

export const EmergencyStopRequestSchema = z
  .object({
    armed: z.boolean(),
    reason: z.string().min(1).max(500),
    confirmed: z.literal(true),
    testRunId: z.string().min(1).max(128).optional(),
    testEvidenceConfirmed: z.literal(true).optional(),
  })
  .refine(
    ({ testRunId, testEvidenceConfirmed }) =>
      (testRunId === undefined) === (testEvidenceConfirmed === undefined),
    {
      message:
        "testRunId and testEvidenceConfirmed must be provided together",
      path: ["testRunId"],
    },
  );
export type EmergencyStopRequest = z.infer<typeof EmergencyStopRequestSchema>;

export const ExecutionReconciliationOrderSchema = z.object({
  paperOrderId: z.string().min(1),
  clientOrderId: z.string().min(1),
  providerOrderId: z.string().nullable(),
  symbol: z.string().min(1),
  side: PaperOrderSideSchema,
  notional: z.number().nonnegative(),
  status: PaperOrderStatusSchema,
  filled: PaperOrderFillSchema,
  reconciliationStatus: z.enum(["reconciled", "missing", "stale", "rejected", "mismatched"]),
  reasonCodes: z.array(z.string()),
});
export type ExecutionReconciliationOrder = z.infer<typeof ExecutionReconciliationOrderSchema>;

export const ExecutionReconciliationPositionSchema = z.object({
  connectedFinancialAccountId: z.string().min(1),
  symbol: z.string().min(1),
  expectedQuantity: z.number().nullable(),
  quantity: z.number().nullable(),
  marketValue: z.number(),
  dataStatus: z.enum(["fresh", "stale", "incomplete", "missing"]),
  reconciliationStatus: z.enum(["reconciled", "missing", "stale", "mismatched"]),
  reasonCodes: z.array(z.string()),
});
export type ExecutionReconciliationPosition = z.infer<typeof ExecutionReconciliationPositionSchema>;

export const ExecutionReconciliationSchema = z.object({
  status: z.enum(["reconciled", "blocked"]),
  missingOrderCount: z.number().int().nonnegative(),
  staleOrderCount: z.number().int().nonnegative(),
  rejectedOrderCount: z.number().int().nonnegative(),
  mismatchedOrderCount: z.number().int().nonnegative(),
  missingPositionCount: z.number().int().nonnegative(),
  stalePositionCount: z.number().int().nonnegative(),
  mismatchedPositionCount: z.number().int().nonnegative(),
  orders: z.array(ExecutionReconciliationOrderSchema),
  positions: z.array(ExecutionReconciliationPositionSchema),
  recoveries: z.array(PaperOrderRecoverySchema).default([]),
  reasonCodes: z.array(z.string()),
  generatedAt: z.string().datetime(),
});
export type ExecutionReconciliation = z.infer<typeof ExecutionReconciliationSchema>;

export const ExecutionControlsSchema = z.object({
  platformAccountId: z.string().min(1),
  selectedEnvironment: z.literal("paper"),
  liveExecutionEnabled: z.literal(false),
  liveExecutionLabel: z.literal("Live execution disabled"),
  manualActionsEnabled: z.literal(true),
  automatedOrdersEnabled: z.boolean(),
  killSwitch: z.enum(["inactive", "armed"]),
  reconciliation: ExecutionReconciliationSchema,
});
export type ExecutionControls = z.infer<typeof ExecutionControlsSchema>;

export const ReleaseGateDecisionSchema = z.enum(["pass", "fail"]);
export type ReleaseGateDecision = z.infer<typeof ReleaseGateDecisionSchema>;

export const ReleaseGateRequiredForSchema = z.enum(["pilot", "production"]);
export type ReleaseGateRequiredFor = z.infer<
  typeof ReleaseGateRequiredForSchema
>;

export const ReleaseGateCapitalLimitSchema = z.object({
  connectedFinancialAccountId: z.string().min(1),
  accountName: z.string().min(1),
  equityUsd: z.number().nonnegative(),
  maxStrategyAllocationPct: z.number().min(0).max(10),
  maxCapitalUsd: z.number().nonnegative(),
});
export type ReleaseGateCapitalLimit = z.infer<
  typeof ReleaseGateCapitalLimitSchema
>;

export const ReleaseGateScopeSchema = z.object({
  environment: z.literal("live"),
  assetClass: z.literal("US equities and ETFs"),
  accountIds: z.array(z.string()),
  accountNames: z.array(z.string()),
  strategyIds: z.array(z.string()),
  strategyNames: z.array(z.string()),
  durationDays: z.number().int().positive(),
  maxCapitalUsd: z.number().nonnegative(),
  maxStrategyAllocationPct: z.number().min(0).max(10),
  maxStrategyDrawdownPct: z.number().min(0).max(30),
  capitalLimits: z.array(ReleaseGateCapitalLimitSchema),
});
export type ReleaseGateScope = z.infer<typeof ReleaseGateScopeSchema>;

export const ReleaseGateCheckSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  owner: z.string().min(1),
  requiredFor: z.array(ReleaseGateRequiredForSchema),
  decision: ReleaseGateDecisionSchema,
  message: z.string().min(1),
  evidence: z.array(z.string()),
  reasonCodes: z.array(z.string()),
});
export type ReleaseGateCheck = z.infer<typeof ReleaseGateCheckSchema>;

export const ReleaseGateApprovalSchema = z.object({
  status: z.enum(["not_approved", "approved", "blocked"]),
  actorUserId: z.string().nullable().default(null),
  reason: z.string().nullable().default(null),
  approvedAt: z.string().datetime().nullable().default(null),
  auditEventId: z.string().nullable().default(null),
  evidenceFingerprint: z.string().nullable().default(null),
});
export type ReleaseGateApproval = z.infer<typeof ReleaseGateApprovalSchema>;

export const ReleaseGateReadinessResponseSchema = z.object({
  platformAccountId: z.string().min(1),
  generatedAt: z.string().datetime(),
  status: z.enum(["ready", "blocked"]),
  scope: ReleaseGateScopeSchema,
  checks: z.array(ReleaseGateCheckSchema),
  approval: ReleaseGateApprovalSchema,
  warnings: z.array(z.string()),
});
export type ReleaseGateReadinessResponse = z.infer<
  typeof ReleaseGateReadinessResponseSchema
>;

export const PilotEnrollmentAccountLimitSchema = z.object({
  connectedFinancialAccountId: z.string().min(1),
  maxCapitalUsd: z.number().finite().nonnegative(),
  maxStrategyAllocationPct: z.number().finite().min(0).max(10),
  maxDrawdownPct: z.number().finite().min(0).max(30),
});
export type PilotEnrollmentAccountLimit = z.infer<
  typeof PilotEnrollmentAccountLimitSchema
>;

export const ReleaseGateSignoffRequestSchema = z.object({
  confirmed: z.literal(true),
  reason: z.string().trim().min(1).max(500),
});
export type ReleaseGateSignoffRequest = z.infer<
  typeof ReleaseGateSignoffRequestSchema
>;

export const PilotEnrollmentStatusSchema = z.enum([
  "pending",
  "active",
  "expired",
  "withdrawn",
  "blocked",
]);
export type PilotEnrollmentStatus = z.infer<
  typeof PilotEnrollmentStatusSchema
>;

export const PilotEnrollmentSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  connectedFinancialAccountIds: z.array(z.string().min(1)).min(1),
  strategyVersionIds: z.array(z.string().min(1)).min(1),
  startedAt: z.string().datetime(),
  expiresAt: z.string().datetime(),
  capitalLimitUsd: z.number().finite().positive(),
  maxStrategyAllocationPct: z.number().finite().min(0).max(10),
  maxDrawdownPct: z.number().finite().min(0).max(30),
  accountLimits: z.array(PilotEnrollmentAccountLimitSchema).default([]),
  releaseGateEvidence: ReleaseGateReadinessResponseSchema.nullable().default(null),
  approvalFingerprint: z.string().length(64),
  activatedBy: z.string().min(1),
  status: PilotEnrollmentStatusSchema,
  blockerReasonCodes: z.array(z.string()),
  idempotencyKey: z.string().min(1),
  lastTransition: z
    .enum(["activated", "deactivated", "expired", "renewed"])
    .nullable(),
  lastTransitionIdempotencyKey: z.string().min(1).nullable(),
  createdAt: z.string().datetime(),
  updatedAt: z.string().datetime(),
});
export type PilotEnrollment = z.infer<typeof PilotEnrollmentSchema>;

export const PilotEnrollmentActivateRequestSchema = z.object({
  confirmed: z.literal(true),
  connectedFinancialAccountIds: z.array(z.string().trim().min(1)).min(1).max(25),
  strategyVersionIds: z.array(z.string().trim().min(1)).min(1).max(25),
  expiresAt: z.string().datetime(),
  capitalLimitUsd: z.number().finite().positive(),
  maxStrategyAllocationPct: z.number().finite().min(0).max(10),
  maxDrawdownPct: z.number().finite().min(0).max(30),
  idempotencyKey: z.string().trim().min(1).max(128),
});
export type PilotEnrollmentActivateRequest = z.infer<
  typeof PilotEnrollmentActivateRequestSchema
>;

export const PilotEnrollmentDeactivateRequestSchema = z.object({
  confirmed: z.literal(true),
  idempotencyKey: z.string().trim().min(1).max(128),
});
export type PilotEnrollmentDeactivateRequest = z.infer<
  typeof PilotEnrollmentDeactivateRequestSchema
>;

export const PilotEnrollmentRenewRequestSchema = z.object({
  confirmed: z.literal(true),
  expiresAt: z.string().datetime(),
  capitalLimitUsd: z.number().finite().positive(),
  maxStrategyAllocationPct: z.number().finite().min(0).max(10),
  maxDrawdownPct: z.number().finite().min(0).max(30),
  idempotencyKey: z.string().trim().min(1).max(128),
});
export type PilotEnrollmentRenewRequest = z.infer<
  typeof PilotEnrollmentRenewRequestSchema
>;

export const AuditEventActionSchema = z.enum([
  "account.context_switched",
  "strategy.created",
  "strategy.validation_completed",
  "strategy.lifecycle_changed",
  "strategy.policy_revised",
  "decision.evaluated",
  "backtest.completed",
  "confidence.changed",
  "paper_order.approved",
  "order_preview.created",
  "paper_order.submitted",
  "paper_order.reconciled",
  "paper_order.recovery_retried",
  "paper_order.recovery_confirmed",
  "paper_order.recovery_cancelled",
  "paper_order.recovery_resolved",
  "paper_order.cancelled",
  "paper_order.replaced",
  "execution.emergency_stop_armed",
  "execution.emergency_stop_released",
  "alpaca.request_recorded",
  "broker_fallback.used",
  "prediction_market.position_sync_blocked",
  "prediction_market.real_cancel_blocked",
  "prediction_market.real_preview_blocked",
  "prediction_market.real_reconciliation_blocked",
  "prediction_market.real_submit_blocked",
  "prediction_market.resolution_sync_blocked",
  "prediction_market.risk_evaluated",
  "prediction_market.simulated_preview_created",
  "prediction_market.watchlist_item_added",
  "prediction_market.watchlist_item_removed",
  "prediction_market.watchlist_research_updated",
  "risk.override_created",
  "release.gate_signed_off",
  "pilot.enrollment_activated",
  "pilot.enrollment_deactivated",
  "pilot.enrollment_expired",
  "pilot.enrollment_renewed",
  "trade_plan.created",
  "trade_plan.state_changed",
  "market_scan.requested",
  "market_scan.completed",
]);
export type AuditEventAction = z.infer<typeof AuditEventActionSchema>;

export const AuditEventObjectTypeSchema = z.enum([
  "platform_account",
  "strategy",
  "validation",
  "decision",
  "backtest",
  "confidence",
  "order_preview",
  "paper_order",
  "execution_control",
  "alpaca_request",
  "broker_fallback_policy",
  "prediction_market_position_sync",
  "prediction_market_order_cancel",
  "prediction_market_order_preview",
  "prediction_market_order_reconciliation",
  "prediction_market_order_submit",
  "prediction_market_simulated_order_preview",
  "prediction_market_resolution_sync",
  "prediction_market_risk_evaluation",
  "prediction_market_watchlist_item",
  "risk_override",
  "release_gate",
  "pilot_enrollment",
  "trade_plan",
  "scan_run",
]);
export type AuditEventObjectType = z.infer<
  typeof AuditEventObjectTypeSchema
>;

export const AuditEventSchema = z.object({
  auditEventId: z.string().min(1),
  platformAccountId: z.string().min(1),
  actorType: z.enum(["user", "system", "provider"]),
  actorId: z.string().min(1),
  action: AuditEventActionSchema,
  objectType: AuditEventObjectTypeSchema,
  objectId: z.string().min(1),
  outcome: z.enum(["succeeded", "blocked", "failed"]),
  reasonCodes: z.array(z.string()),
  reason: z.string().nullable().default(null),
  evidenceFingerprint: z.string().nullable().default(null),
  testRunId: z.string().nullable().default(null),
  requestMetadata: ProviderRequestMetadataSchema.nullable(),
  idempotencyKey: z.string().min(1),
  occurredAt: z.string().datetime(),
});
export type AuditEvent = z.infer<typeof AuditEventSchema>;

export const PerformanceSourceSchema = z.object({
  sourceId: z.string().min(1),
  sourceType: z.enum([
    "portfolio_snapshot",
    "paper_order",
    "provider_transaction",
  ]),
  connectedFinancialAccountId: z.string().nullable().default(null),
  recordedAt: z.string().datetime(),
  dataStatus: z.enum(["fresh", "stale", "incomplete", "missing"]),
  evaluatedPeriodStart: z.string().datetime().nullable().default(null),
  evaluatedPeriodEnd: z.string().datetime().nullable().default(null),
  limitations: z.array(z.string()).default([]),
}).strict();
export type PerformanceSource = z.infer<typeof PerformanceSourceSchema>;

export const PerformanceAttributionRowSchema = z.object({
  attributionType: z.enum(["account", "strategy", "position"]),
  id: z.string().min(1),
  label: z.string().min(1),
  connectedFinancialAccountId: z.string().nullable().default(null),
  connectedFinancialAccountIds: z.array(z.string()).default([]),
  strategyId: z.string().nullable().default(null),
  strategyVersionIds: z.array(z.string()).default([]),
  symbol: z.string().nullable().default(null),
  quantity: z.number().nullable().default(null),
  marketValue: z.number().nullable().default(null),
  allocationPct: z.number().nullable().default(null),
  activityCount: z.number().int().nonnegative().default(0),
  activityNotional: z.number().nonnegative().default(0),
  realizedPnl: z.number().nullable().default(null),
  unrealizedPnl: z.number().nullable().default(null),
  cashFlows: z.number().nullable().default(null),
  fees: z.number().nullable().default(null),
  otherAdjustments: z.number().nullable().default(null),
  netPnl: z.number().nullable().default(null),
  netPnlPct: z.number().nullable().default(null),
  observedEquityChange: z.number().nullable().default(null),
  observedEquityChangePct: z.number().nullable().default(null),
  dataStatus: z.enum(["fresh", "stale", "incomplete", "missing"]),
  attributionStatus: z.enum(["complete", "partial", "unavailable"]),
  sourceIds: z.array(z.string()).default([]),
  sourceTimes: z.array(z.string().datetime()).default([]),
  limitations: z.array(z.string()).default([]),
});
export type PerformanceAttributionRow = z.infer<
  typeof PerformanceAttributionRowSchema
>;

export const PerformanceAuditCoverageSchema = z.object({
  eventCount: z.number().int().nonnegative(),
  recommendationCount: z.number().int().nonnegative(),
  approvalCount: z.number().int().nonnegative(),
  riskDecisionCount: z.number().int().nonnegative(),
  orderCount: z.number().int().nonnegative(),
  fillCount: z.number().int().nonnegative(),
  overrideCount: z.number().int().nonnegative(),
  operatorActionCount: z.number().int().nonnegative(),
  appendOnly: z.literal(true),
  rawPayloadsStored: z.literal(false),
  missingEventTypes: z.array(z.string()).default([]),
  missingObjectIds: z.array(z.string()).default([]),
});
export type PerformanceAuditCoverage = z.infer<
  typeof PerformanceAuditCoverageSchema
>;

export const PerformanceAttributionSchema = z.object({
  platformAccountId: z.string().min(1),
  periodStart: z.string().datetime().nullable().default(null),
  periodEnd: z.string().datetime().nullable().default(null),
  generatedAt: z.string().datetime(),
  totalEquity: z.number(),
  realizedPnl: z.number().nullable().default(null),
  unrealizedPnl: z.number().nullable().default(null),
  cashFlows: z.number().nullable().default(null),
  fees: z.number().nullable().default(null),
  otherAdjustments: z.number().nullable().default(null),
  netPnl: z.number().nullable().default(null),
  netPnlPct: z.number().nullable().default(null),
  observedEquityChange: z.number().nullable().default(null),
  observedEquityChangePct: z.number().nullable().default(null),
  freshnessStatus: z.enum(["fresh", "stale", "incomplete", "missing"]),
  attributionStatus: z.enum(["complete", "partial", "unavailable"]),
  accountAttributions: z.array(PerformanceAttributionRowSchema),
  strategyAttributions: z.array(PerformanceAttributionRowSchema),
  positionAttributions: z.array(PerformanceAttributionRowSchema),
  sourceData: z.array(PerformanceSourceSchema),
  auditCoverage: PerformanceAuditCoverageSchema,
  auditEvents: z.array(AuditEventSchema).default([]),
  transactionEvidenceStatus: z
    .enum(["complete", "partial", "unavailable"])
    .default("unavailable"),
  transactionEvidenceLimitations: z.array(z.string()).default([]),
  limitations: z.array(z.string()).default([]),
});
export type PerformanceAttribution = z.infer<typeof PerformanceAttributionSchema>;

export const HealthResponseSchema = z.object({
  service: z.string(),
  status: z.literal("ok"),
  version: z.string(),
});
export type HealthResponse = z.infer<typeof HealthResponseSchema>;

export const PlatformAccountSchema = z.object({
  id: z.string().uuid(),
  name: z.string().min(1),
  status: PlatformAccountStatusSchema,
  defaultCurrency: z.string().length(3),
  createdAt: z.string().datetime(),
});
export type PlatformAccount = z.infer<typeof PlatformAccountSchema>;

export const MeResponseSchema = z
  .object({
    userId: z.string().min(1),
    email: z.string().email(),
    profileType: ProfileTypeSchema,
    activePlatformAccountId: z.string().min(1).nullable(),
    accessiblePlatformAccountIds: z.array(z.string().min(1)),
  })
  .strict();
export type MeResponse = z.infer<typeof MeResponseSchema>;

export const PlatformAccountViewSchema = z
  .object({
    id: z.string().min(1),
    name: z.string().min(1),
    status: PlatformAccountStatusSchema,
    defaultCurrency: z.string().length(3),
    createdAt: z.string().min(1),
    allowedAssetClasses: z.array(z.string()),
    featureFlags: z.array(z.string()),
    riskLimits: z.record(z.string()),
    memberCount: z.number().int().nonnegative(),
    killSwitch: z.enum(["inactive", "armed"]),
  })
  .strict();
export type PlatformAccountView = z.infer<typeof PlatformAccountViewSchema>;

export const UserProfileResponseSchema = z
  .object({
    userId: z.string().min(1),
    email: z.string().email(),
    displayName: z.string(),
    profileType: ProfileTypeSchema,
    status: z.enum(["active", "invited", "disabled", "archived"]),
    assignedPlatformAccountId: z.string().min(1).nullable(),
    accessiblePlatformAccountIds: z.array(z.string().min(1)),
    allowedActions: z.array(z.string()),
    restrictedActions: z.array(z.string()),
    lastLoginAt: z.string().min(1),
    activePlatformAccountId: z.string().min(1).nullable(),
  })
  .strict();
export type UserProfileResponse = z.infer<typeof UserProfileResponseSchema>;

export const AlertSummarySchema = z
  .object({
    id: z.string().min(1),
    platformAccountId: z.string().min(1),
    severity: z.enum(["info", "warning", "critical"]),
    title: z.string().min(1),
    reasonCodes: z.array(z.string()),
    createdAt: z.string().datetime(),
    acknowledged: z.boolean(),
  })
  .strict();
export type AlertSummary = z.infer<typeof AlertSummarySchema>;

export const ProviderRequestSchema = z
  .object({
    id: z.string().min(1),
    platformAccountId: z.string().min(1),
    provider: z.enum(["ALPACA", "SCHWAB", "ROBINHOOD", "POLYMARKET"]),
    providerEnvironment: z.enum(["paper", "live", "real"]),
    endpointFamily: z.string().min(1),
    requestType: z.string().min(1),
    symbols: z.array(z.string()),
    timeframe: z.string().nullable(),
    feed: z.string().nullable(),
    adjustment: z.string().nullable(),
    requestHash: z.string().min(1),
    responseHash: z.string().nullable(),
    barCount: z.number().int().nonnegative().nullable(),
    missingDataFlags: z.array(z.string()),
    providerRequestId: z.string().min(1),
    retrievedAt: z.string().datetime(),
    expiresAt: z.string().datetime(),
    error: z.string().nullable(),
    rawPayloadStored: z.literal(false),
    source: z.enum(["provider", "static_fixture"]),
  })
  .strict();
export type ProviderRequest = z.infer<typeof ProviderRequestSchema>;

export const AccountSettingsSchema = z
  .object({
    platformAccountId: z.string().min(1),
    decisionSettings: z.record(z.string()),
    riskSettings: z.record(z.string()),
    alpacaDataSettings: z.record(z.string()),
    confidenceThresholds: z.record(z.string()),
    cacheTtls: z.record(z.string()),
    supportedStrategySymbols: z.array(z.string()),
    rawDebugPayloadsEnabled: z.boolean(),
  })
  .strict();
export type AccountSettings = z.infer<typeof AccountSettingsSchema>;

export const SupportedStrategySymbolsSchema = z
  .object({
    platformAccountId: z.string().min(1),
    symbols: z.array(z.string()),
    fallbackSymbols: z.array(z.string()),
  })
  .strict();
export type SupportedStrategySymbols = z.infer<
  typeof SupportedStrategySymbolsSchema
>;

export const RetentionPolicySchema = z
  .object({
    platformAccountId: z.string().min(1),
    decisionRunsDays: z.number().int().nonnegative(),
    backtestResultsDays: z.number().int().nonnegative(),
    auditEventsDays: z.number().int().nonnegative(),
    providerRequestMetadataDays: z.number().int().nonnegative(),
    rawDebugPayloadDays: z.number().int().nonnegative(),
    portfolioSnapshotHistoryDays: z.number().int().positive().default(730),
    rawDebugPayloadsEnabled: z.boolean(),
    fullHistoricalOhlcvPersisted: z.boolean(),
  })
  .strict();
export type RetentionPolicy = z.infer<typeof RetentionPolicySchema>;

export const BacktestTradeSchema = z
  .object({
    tradeId: z.string().min(1),
    backtestId: z.string().min(1),
    platformAccountId: z.string().min(1),
    strategyId: z.string().min(1),
    strategyVersionId: z.string().min(1),
    symbol: z.string().min(1),
    side: z.enum(["buy", "sell"]),
    quantity: z.number().nonnegative(),
    price: z.number().nonnegative(),
    notional: z.number().nonnegative(),
    cashBalanceAfter: z.number(),
    stockAllocationAfterPct: z.number().min(0).max(100),
    cashAllocationAfterPct: z.number().min(0).max(100),
    decisionAction: z.enum([
      "BUY",
      "SELL",
      "HOLD_STOCK",
      "HOLD_CASH",
      "REBALANCE",
      "PAUSE",
    ]),
    reasonCodes: z.array(z.string()),
    executedAt: z.string().datetime(),
  })
  .strict();
export type BacktestTrade = z.infer<typeof BacktestTradeSchema>;

export const BacktestEquityCurvePointSchema = z
  .object({
    backtestId: z.string().min(1),
    platformAccountId: z.string().min(1),
    timestamp: z.string().datetime(),
    equity: z.number(),
    stockMarketValue: z.number().nonnegative(),
    cashBalance: z.number(),
    stockAllocationPct: z.number().min(0).max(100),
    cashAllocationPct: z.number().min(0).max(100),
    drawdownPct: z.number().max(0),
  })
  .strict();
export type BacktestEquityCurvePoint = z.infer<
  typeof BacktestEquityCurvePointSchema
>;

export const ConnectedAccountResponseSchema = z
  .object({
    id: z.string().min(1),
    platformAccountId: z.string().min(1),
    provider: z.enum([
      "Alpaca",
      "Manual CSV",
      "Charles Schwab",
      "Robinhood Crypto",
    ]),
    nickname: z.string().min(1),
    kind: ConnectedFinancialAccountKindSchema,
    status: z.enum(["active", "inactive"]),
    equity: z.number().nonnegative(),
    cash: z.number().nonnegative(),
    buyingPower: z.number().nonnegative(),
    freshness: z.enum(["fresh", "stale", "incomplete", "missing"]),
    reconciliationStatus: z.enum(["reconciled", "unreconciled"]),
    syncStatus: z.enum(["synced", "needs_sync"]),
    requestMetadata: z.array(ProviderRequestMetadataSchema),
    providerAccountId: z.string().min(1).nullable(),
    capabilities: z.array(z.string()),
    lastAttemptedRefreshAt: z.string().nullable(),
    lastSuccessfulRefreshAt: z.string().nullable(),
    syncError: z.string().nullable(),
  })
  .strict();
export type ConnectedAccountResponse = z.infer<
  typeof ConnectedAccountResponseSchema
>;

export const WorkerJobNameSchema = z.enum([
  "account_sync",
  "ai_generation",
  "backtest",
  "contact_import",
  "connector_sandbox",
  "data_ingestion",
  "holdings_review",
  "market_scan",
  "notification",
  "notification_fanout",
  "optimization",
  "paper_execution",
  "plan_outcomes",
  "pre_open_check",
  "reconciliation",
  "strategy_validation",
]);
export type WorkerJobName = z.infer<typeof WorkerJobNameSchema>;

export const WorkerJobContextSchema = z
  .object({
    platform_account_id: z.string().min(1),
    requested_by_user_id: z.string().min(1),
    trace_id: z.string().min(1),
    correlation_id: z.string().min(1).nullable().optional(),
    environment: z.string().min(1).optional(),
    connected_financial_account_id: z.string().min(1).nullable().optional(),
  })
  .strict();
export type WorkerJobContext = z.infer<typeof WorkerJobContextSchema>;

export const VerifiedTradeCallAccountInputsSchema = z
  .object({
    risk_policy: z
      .object({
        paper_only: z.boolean(),
        no_shorting: z.boolean(),
        no_options: z.boolean(),
        max_single_position_pct: z.number().finite(),
        data_freshness_tolerance_minutes: z.number().int().positive().nullable(),
      })
      .strict(),
    position: z
      .object({
        quantity: z.number().finite().nullable(),
        as_of: z.string().min(1).nullable(),
      })
      .strict(),
    asset_validation: z
      .object({
        validated_at: z.string().min(1),
        request_id: z.string().min(1),
      })
      .strict(),
    sizing: z
      .object({
        equity: z.number().finite().nullable(),
        cash_balance: z.number().finite().nullable(),
        position_market_value: z.number().finite().nullable(),
        cash_buffer_pct: z.number().finite().nullable(),
        strategy_allocation_limit_pct: z.number().finite().nullable(),
        strategy_remaining_budget_value: z.number().finite().nullable(),
      })
      .strict()
      .optional(),
  })
  .strict();
export type VerifiedTradeCallAccountInputs = z.infer<
  typeof VerifiedTradeCallAccountInputsSchema
>;

export const VerifiedTradeCallJobPayloadSchema = z
  .object({
    kind: z.literal("verified_trade_call"),
    run_id: z.string().min(1),
    ticker: z.string().regex(/^[A-Z]{1,5}$/),
    timeframe: z.literal("swing"),
    strategy_type: z.literal("long_only"),
    minimum_rr: z.number().positive().finite(),
    risk_per_trade_pct: z.number().nonnegative().max(10).finite(),
    max_spread_pct: z.number().positive().max(10).finite(),
    minimum_liquidity: z.number().int().nonnegative().finite().optional(),
    minimum_dollar_volume: z.number().nonnegative().finite().optional(),
    require_human_approval: z.boolean().default(true),
    avoid_earnings_window: z.boolean().default(true),
    retryable_verifier_fields: z.array(z.string().min(1)).default([]),
    account_inputs: VerifiedTradeCallAccountInputsSchema.optional(),
    demo: z.boolean().optional(),
    scan_run_id: z
      .string()
      .regex(/^scan-[a-f0-9]{8,59}$/)
      .optional(),
  })
  .strict();
export type VerifiedTradeCallJobPayload = z.infer<
  typeof VerifiedTradeCallJobPayloadSchema
>;

/** Overrides may only tighten the default scan filters. */
export const ScanFilterOverridesSchema = z
  .object({
    min_close: z.number().min(10).max(100_000).finite().optional(),
    min_avg_dollar_volume_20: z.number().min(0).max(1e13).finite().optional(),
    min_atr_pct: z.number().min(1).max(8).finite().optional(),
    max_atr_pct: z.number().min(1).max(8).finite().optional(),
  })
  .strict()
  .refine(
    ({ min_atr_pct, max_atr_pct }) =>
      (min_atr_pct ?? 1) <= (max_atr_pct ?? 8),
    { message: "min_atr_pct must not exceed max_atr_pct" },
  );
export type ScanFilterOverrides = z.infer<typeof ScanFilterOverridesSchema>;

export const MarketScanJobPayloadSchema = z
  .object({
    session_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
    universe_id: z.string().min(1),
    max_finalists: z.number().int().min(1).max(25).default(10),
    filter_overrides: ScanFilterOverridesSchema.optional(),
  })
  .strict();
export type MarketScanJobPayload = z.infer<typeof MarketScanJobPayloadSchema>;

const WorkerJobPayloadSchemas = {
  account_sync: z
    .object({
      provider: z.string().min(1),
      connected_financial_account_id: z.string().min(1).optional(),
      provider_environment: z.string().min(1).optional(),
    })
    .strict(),
  ai_generation: z
    .object({
      prompt: z.string().min(1),
      model: z.string().min(1).optional(),
      input: z.unknown().optional(),
      output: z.unknown().optional(),
    })
    .strict(),
  backtest: z
    .object({
      strategy_version_id: z.string().min(1),
      automation_cycle_id: z.string().min(1).optional(),
      symbol: z.string().min(1).optional(),
      start_date: z.string().min(1).optional(),
      end_date: z.string().min(1).optional(),
      timeframe: z.string().min(1).optional(),
    })
    .strict(),
  connector_sandbox: z
    .object({
      connector: z.string().min(1),
      operation: z.string().min(1),
      input: z.unknown().optional(),
    })
    .strict(),
  contact_import: z
    .object({
      import_id: z.string().min(1),
    })
    .strict(),
  data_ingestion: z
    .object({
      symbol: z.string().min(1).optional(),
      symbols: z.array(z.string().min(1)).optional(),
      universe_id: z.string().min(1).optional(),
      session_date: z
        .string()
        .regex(/^\d{4}-\d{2}-\d{2}$/)
        .optional(),
      start_date: z.string().min(1).optional(),
      end_date: z.string().min(1).optional(),
      timeframe: z.string().min(1).optional(),
    })
    .strict()
    .refine(
      ({ symbol, symbols, universe_id }) =>
        [symbol, symbols, universe_id].filter((value) => value !== undefined)
          .length === 1,
      { message: "Name exactly one of symbol, symbols, or universe_id" },
    ),
  holdings_review: z
    .object({
      connected_financial_account_id: z.string().min(1).optional(),
      session_date: z
        .string()
        .regex(/^\d{4}-\d{2}-\d{2}$/)
        .optional(),
    })
    .strict(),
  market_scan: MarketScanJobPayloadSchema,
  notification: z
    .object({
      delivery_id: z.string().min(1),
      notification_id: z.string().min(1),
      channel: z.enum(["email", "sms", "chat"]),
    })
    .strict(),
  notification_fanout: z
    .object({
      broadcast_id: z.string().min(1),
    })
    .strict(),
  optimization: z
    .object({
      optimization_run_id: z.string().min(1),
      strategy_version_id: z.string().min(1).optional(),
    })
    .strict(),
  paper_execution: z
    .object({
      automation_deployment_id: z.string().min(1),
      strategy_version_id: z.string().min(1),
      automation_cycle_id: z.string().min(1).optional(),
      environment: z.enum(["paper", "live"]).optional(),
      mode: z.enum(["supervised", "automatic"]).optional(),
      schedule: z.string().min(1).optional(),
      tick_window: z.string().min(1).optional(),
      trigger: z.string().min(1).optional(),
      caps: z
        .object({
          max_notional_per_order: z.number().positive().finite(),
          max_daily_notional: z.number().positive().finite(),
          max_daily_orders: z.number().int().positive().finite(),
        })
        .strict()
        .optional(),
      pilot_capital_limit_usd: z.number().nonnegative().finite().optional(),
      pilot_strategy_allocation_pct: z
        .number()
        .min(0)
        .max(100)
        .finite()
        .optional(),
      pilot_drawdown_pct: z.number().min(0).max(100).finite().optional(),
      strategy_policy_version: z.number().int().positive().finite().optional(),
    })
    .strict(),
  plan_outcomes: z
    .object({
      session_date: z
        .string()
        .regex(/^\d{4}-\d{2}-\d{2}$/)
        .optional(),
    })
    .strict(),
  pre_open_check: z
    .object({
      session_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
    })
    .strict(),
  reconciliation: z
    .object({
      paper_order_id: z.string().min(1),
      client_order_id: z.string().min(1).optional(),
    })
    .strict(),
  strategy_validation: VerifiedTradeCallJobPayloadSchema,
} as const;

export const WorkerJobEnvelopeSchema = z
  .object({
    schema_version: z.literal(WORKER_JOB_SCHEMA_VERSION),
    attempts: z.number().int().nonnegative().default(0),
    id: z.string().min(1).optional(),
    job_id: z.string().min(1).optional(),
    job_name: WorkerJobNameSchema.optional(),
    type: WorkerJobNameSchema.optional(),
    queue_name: z.string().min(1).optional(),
    platform_account_id: z.string().min(1).optional(),
    requested_by_user_id: z.string().min(1).optional(),
    trace_id: z.string().min(1).optional(),
    correlation_id: z.string().min(1).nullable().optional(),
    environment: z.string().min(1).optional(),
    connected_financial_account_id: z.string().min(1).nullable().optional(),
    context: WorkerJobContextSchema.optional(),
    request_key: z.string().min(1).nullable().optional(),
    payload: z.record(z.unknown()).default({}),
  })
  .strict()
  .refine(({ id, job_id }) => Boolean(id || job_id), {
    message: "Worker job envelope requires id or job_id",
    path: ["job_id"],
  })
  .refine(({ job_name, type }) => Boolean(job_name || type), {
    message: "Worker job envelope requires job_name or type",
    path: ["job_name"],
  })
  .refine(({ id, job_id }) => !id || !job_id || id === job_id, {
    message: "Worker job envelope id aliases must match",
    path: ["job_id"],
  })
  .refine(({ job_name, type }) => !job_name || !type || job_name === type, {
    message: "Worker job envelope job-name aliases must match",
    path: ["job_name"],
  })
  .refine(
    ({ platform_account_id, context }) =>
      Boolean(platform_account_id || context?.platform_account_id),
    {
      message:
        "Worker job envelope requires platform_account_id or context.platform_account_id",
      path: ["platform_account_id"],
    },
  )
  .refine(
    ({ requested_by_user_id, context }) =>
      Boolean(requested_by_user_id || context?.requested_by_user_id),
    {
      message:
        "Worker job envelope requires requested_by_user_id or context.requested_by_user_id",
      path: ["requested_by_user_id"],
    },
  )
  .refine(({ trace_id, context }) => Boolean(trace_id || context?.trace_id), {
    message: "Worker job envelope requires trace_id or context.trace_id",
    path: ["trace_id"],
  })
  .refine(
    ({ platform_account_id, context }) =>
      !platform_account_id ||
      !context?.platform_account_id ||
      platform_account_id === context.platform_account_id,
    {
      message: "Worker job envelope account context must match",
      path: ["platform_account_id"],
    },
  )
  .refine(
    ({ requested_by_user_id, context }) =>
      !requested_by_user_id ||
      !context?.requested_by_user_id ||
      requested_by_user_id === context.requested_by_user_id,
    {
      message: "Worker job envelope requester context must match",
      path: ["requested_by_user_id"],
    },
  )
  .refine(
    ({ trace_id, context }) =>
      !trace_id || !context?.trace_id || trace_id === context.trace_id,
    {
      message: "Worker job envelope trace context must match",
      path: ["trace_id"],
    },
  )
  .refine(
    ({ environment, context }) =>
      !environment ||
      !context?.environment ||
      environment === context.environment,
    {
      message: "Worker job envelope environment context must match",
      path: ["environment"],
    },
  )
  .refine(
    ({ correlation_id, context }) =>
      !correlation_id ||
      !context?.correlation_id ||
      correlation_id === context.correlation_id,
    {
      message: "Worker job envelope correlation context must match",
      path: ["correlation_id"],
    },
  )
  .refine(
    ({ connected_financial_account_id, context }) =>
      !connected_financial_account_id ||
      !context?.connected_financial_account_id ||
      connected_financial_account_id === context.connected_financial_account_id,
    {
      message: "Worker job envelope connected-account context must match",
      path: ["connected_financial_account_id"],
    },
  )
  .superRefine(({ job_name, type, payload }, ctx) => {
    const resolvedJobName = job_name ?? type;
    const schema = resolvedJobName
      ? WorkerJobPayloadSchemas[resolvedJobName]
      : undefined;
    if (!schema) return;
    if (!schema.safeParse(payload).success) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `Invalid ${resolvedJobName} worker job payload`,
        path: ["payload"],
      });
    }
  })
  .transform((envelope) => ({
    ...envelope,
    environment:
      envelope.environment ?? envelope.context?.environment ?? "worker",
  }));
export type WorkerJobEnvelope = z.infer<typeof WorkerJobEnvelopeSchema>;

export const RepositionStateSchema = z.enum([
  "EXIT",
  "TRIM",
  "RAISE_STOP",
  "ADD",
  "HOLD",
]);
export type RepositionState = z.infer<typeof RepositionStateSchema>;

export const RepositionProposedActionSchema = z
  .object({
    id: z.string().min(1),
    role: z.literal("holdings_review"),
    security: z.string().min(1),
    action: z.enum(["buy", "sell", "none"]),
    side: OrderPreviewSideSchema.nullable(),
    notional: z.number().nonnegative().nullable(),
    targetWeightPct: z.number().min(0).max(100).nullable(),
    basis: z.string().min(1),
    reasonCodes: z.array(z.string()),
    requiresUserPreview: z.literal(true),
    quantityEstimate: z.number().nonnegative().nullable().optional(),
  })
  .strict();
export type RepositionProposedAction = z.infer<
  typeof RepositionProposedActionSchema
>;

export const TaxGateLotSchema = z
  .object({
    sourceId: z.string().min(1),
    connectedFinancialAccountId: z.string().min(1),
    quantity: z.number().positive(),
    unitCost: z.number().nullable(),
    costBasis: z.number().nullable(),
    acquisitionDate: z.string().min(1),
    holdingPeriod: z.enum(["short_term", "long_term"]),
    longTermDate: z.string().min(1),
    daysUntilLongTerm: z.number().int().nonnegative(),
    estimatedGainLoss: z.number().nullable(),
    flags: z.array(z.string()),
  })
  .strict();
export type TaxGateLot = z.infer<typeof TaxGateLotSchema>;

export const TaxGateSchema = z
  .object({
    actionId: z.string().min(1),
    status: z.enum(["complete", "conditional"]),
    method: z.literal("FIFO"),
    symbol: z.string().min(1),
    connectedFinancialAccountId: z.string().min(1),
    saleDate: z.string().min(1),
    saleQuantity: z.number().positive().nullable(),
    salePrice: z.number().positive().nullable(),
    lots: z.array(TaxGateLotSchema),
    realizedGainLoss: z
      .object({
        shortTerm: z.number(),
        longTerm: z.number(),
        total: z.number(),
      })
      .strict()
      .nullable(),
    taxEstimate: z
      .object({
        status: z.literal("NOT_CONFIGURED"),
        amount: z.number().nullable(),
        reasonCode: z.string().min(1),
      })
      .strict(),
    washSale: z
      .object({
        windowStart: z.string().min(1),
        windowEnd: z.string().min(1),
        lossPossible: z.boolean(),
        purchases: z.array(
          z
            .object({
              sourceId: z.string().min(1),
              connectedFinancialAccountId: z.string().min(1),
              date: z.string().min(1),
              quantity: z.number().positive(),
              activityType: z.enum(["fill", "dividend_reinvestment"]),
            })
            .strict(),
        ),
      })
      .strict(),
    reasonCodes: z.array(z.string()),
    missingInputs: z.array(z.string()),
    openQuestions: z.array(z.string()),
  })
  .strict();
export type TaxGate = z.infer<typeof TaxGateSchema>;

export const RepositionProposalSchema = z
  .object({
    proposalId: z.string().min(1),
    platformAccountId: z.string().min(1),
    connectedFinancialAccountId: z.string().min(1),
    reviewId: z.string().min(1),
    sessionDate: z.string().min(1),
    symbol: z.string().min(1),
    state: RepositionStateSchema,
    currentWeight: z.number().min(0),
    targetWeight: z.number().min(0).max(100).nullable(),
    bandLow: z.number().min(0).max(100).nullable(),
    bandHigh: z.number().min(0).max(100).nullable(),
    proposedAction: RepositionProposedActionSchema,
    trailingStop: z.number().positive().nullable(),
    taxGate: TaxGateSchema.nullable(),
    reasonCodes: z.array(z.string()),
    missingInputs: z.array(z.string()),
    status: z.enum(["open", "superseded", "converted"]),
    lastPreviewId: z.string().min(1).nullable().optional(),
    createdAt: z.string().datetime(),
    updatedAt: z.string().datetime(),
  })
  .strict()
  .refine(
    ({ state, taxGate }) =>
      (state !== "EXIT" && state !== "TRIM") || taxGate !== null,
    { message: "EXIT and TRIM proposals require a tax gate", path: ["taxGate"] },
  );
export type RepositionProposal = z.infer<typeof RepositionProposalSchema>;

export const CreateHoldingsReviewRequestSchema = z
  .object({
    connectedFinancialAccountId: z.string().min(1).max(160),
    sessionDate: z
      .string()
      .regex(/^\d{4}-\d{2}-\d{2}$/)
      .nullable()
      .optional(),
  })
  .strict();
export type CreateHoldingsReviewRequest = z.infer<
  typeof CreateHoldingsReviewRequestSchema
>;

export const HoldingsReviewQueuedSchema = z
  .object({
    platformAccountId: z.string().min(1),
    connectedFinancialAccountId: z.string().min(1),
    sessionDate: z.string().nullable(),
    status: z.literal("queued"),
    jobId: z.string().min(1),
    queueName: z.string().min(1),
    requestKey: z.string().min(1),
    traceId: z.string().min(1),
    createdAt: z.string().datetime(),
  })
  .strict();
export type HoldingsReviewQueued = z.infer<typeof HoldingsReviewQueuedSchema>;

export const RepositionPaperPreviewSchema = z
  .object({
    proposal: RepositionProposalSchema,
    preview: PaperOrderPreviewSchema,
    taxGateStatus: z.enum(["complete", "conditional", "not_applicable"]),
    warnings: z.array(z.string()),
  })
  .strict();
export type RepositionPaperPreview = z.infer<
  typeof RepositionPaperPreviewSchema
>;
