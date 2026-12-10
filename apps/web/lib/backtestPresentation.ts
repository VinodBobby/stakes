import type { BacktestResult } from "@stakes/contracts";

export function backtestMovingAverageWindows(
  definition: BacktestResult["strategyDefinition"] | undefined,
) {
  if (!definition || Object.keys(definition).length === 0) return null;

  const readDays = (value: unknown) =>
    typeof value === "number" && Number.isInteger(value) && value > 0
      ? value
      : 1;

  return {
    entryDays: readDays(
      definition.entryMovingAverageDays ?? definition.entry_moving_average_days,
    ),
    exitDays: readDays(
      definition.exitMovingAverageDays ?? definition.exit_moving_average_days,
    ),
  };
}

const formatPercent = (value: number) =>
  `${new Intl.NumberFormat("en-US", {
    maximumFractionDigits: 1,
    minimumFractionDigits: 1,
  }).format(value)}%`;

export const formatBenchmarkDelta = (
  status: BacktestResult["status"],
  benchmarkDeltaPct: number | null | undefined,
) => {
  if (status === "queued" || status === "running") {
    return "Pending";
  }
  if (benchmarkDeltaPct == null) {
    return "Unavailable";
  }

  const normalizedValue = Math.abs(benchmarkDeltaPct) < 0.05
    ? 0
    : benchmarkDeltaPct;
  return `${normalizedValue > 0 ? "+" : ""}${formatPercent(normalizedValue)}`;
};
