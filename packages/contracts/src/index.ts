import { z } from "zod";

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
});
export type PortfolioHolding = z.infer<typeof PortfolioHoldingSchema>;

export const PortfolioSnapshotSchema = z.object({
  id: z.string().min(1),
  platformAccountId: z.string().min(1),
  connectedFinancialAccountId: z.string().min(1),
  provider: z.enum(["Alpaca", "Manual CSV"]),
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
  source: z.enum(["alpaca_account_sync", "manual_import"]),
  warnings: z.array(z.string()),
});
export type PortfolioSnapshot = z.infer<typeof PortfolioSnapshotSchema>;

export const JobStatusSchema = z.enum([
  "queued",
  "running",
  "completed",
  "failed",
  "cancelled",
]);
export type JobStatus = z.infer<typeof JobStatusSchema>;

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
