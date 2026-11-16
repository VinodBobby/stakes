export type WorkflowReadinessStatus = "complete" | "blocked" | "pending";

export function getWorkflowReadinessSummary(
  items: ReadonlyArray<{ status: WorkflowReadinessStatus }>,
  isLoading: boolean,
) {
  if (isLoading) {
    return {
      completedCount: 0,
      blockedCount: 0,
      isLoading: true,
    };
  }

  return {
    completedCount: items.filter((item) => item.status === "complete").length,
    blockedCount: items.filter((item) => item.status === "blocked").length,
    isLoading: false,
  };
}
