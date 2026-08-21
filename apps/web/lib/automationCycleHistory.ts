type Identifiable = { id: string };

export function appendAutomationCyclePage<T extends Identifiable>(
  current: T[],
  page: { items: T[] },
): T[] {
  const existingIds = new Set(current.map((cycle) => cycle.id));
  return [
    ...current,
    ...page.items.filter((cycle) => !existingIds.has(cycle.id)),
  ];
}

export function automationCycleHistoryStatus(hasMore: boolean): string {
  return hasMore
    ? "Older cycle history is available."
    : "No older cycle history is available.";
}
