export type WorkflowReadinessStatus =
  | "complete"
  | "blocked"
  | "error"
  | "pending";

export function getWorkflowReadinessSummary(
  items: ReadonlyArray<{ status: WorkflowReadinessStatus }>,
  isLoading: boolean,
) {
  if (isLoading) {
    return {
      completedCount: 0,
      blockedCount: 0,
      errorCount: 0,
      isLoading: true,
    };
  }

  return {
    completedCount: items.filter((item) => item.status === "complete").length,
    blockedCount: items.filter(
      (item) => item.status === "blocked" || item.status === "error",
    ).length,
    errorCount: items.filter((item) => item.status === "error").length,
    isLoading: false,
  };
}
