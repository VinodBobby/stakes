import { z } from "zod";

export const ProfileTypeSchema = z.enum(["admin", "regular_user"]);
export type ProfileType = z.infer<typeof ProfileTypeSchema>;

export const PlatformAccountStatusSchema = z.enum([
  "active",
  "suspended",
  "archived",
  "disabled"
]);
export type PlatformAccountStatus = z.infer<typeof PlatformAccountStatusSchema>;

export const ConnectedFinancialAccountKindSchema = z.enum([
  "paper",
  "live_read_only",
  "live_executable"
]);
export type ConnectedFinancialAccountKind = z.infer<
  typeof ConnectedFinancialAccountKindSchema
>;

export const JobStatusSchema = z.enum([
  "queued",
  "running",
  "completed",
  "failed",
  "cancelled"
]);
export type JobStatus = z.infer<typeof JobStatusSchema>;

export const HealthResponseSchema = z.object({
  service: z.string(),
  status: z.literal("ok"),
  version: z.string()
});
export type HealthResponse = z.infer<typeof HealthResponseSchema>;

export const PlatformAccountSchema = z.object({
  id: z.string().uuid(),
  name: z.string().min(1),
  status: PlatformAccountStatusSchema,
  defaultCurrency: z.string().length(3),
  createdAt: z.string().datetime()
});
export type PlatformAccount = z.infer<typeof PlatformAccountSchema>;

