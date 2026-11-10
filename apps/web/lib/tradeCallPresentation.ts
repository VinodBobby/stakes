import type { TradeCall } from "@stakes/contracts";

export const formatRewardRiskMultiple = (value: number | null | undefined) =>
  value === null || value === undefined
    ? null
    : `${new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(value)}R`;

export const formatTradeCallRiskReward = (
  riskReward: TradeCall["riskReward"],
) => {
  if (!riskReward) {
    return "No risk/reward target";
  }
  const targets: Array<[string, number | null | undefined]> = [
    ["T1", riskReward.rrToT1],
    ["T2", riskReward.rrToT2],
  ];
  const parts = targets.flatMap(([label, value]) => {
    const multiple = formatRewardRiskMultiple(value);
    return multiple ? [`${multiple} to ${label}`] : [];
  });
  return parts.length > 0 ? parts.join(", ") : "No risk/reward target";
};
