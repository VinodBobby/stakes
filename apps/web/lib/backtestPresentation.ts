import type { BacktestResult } from "@stakes/contracts";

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
