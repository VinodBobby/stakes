"use client";

import {
  PRICE_HISTORY_PERIODS,
  type PriceHistoryPeriod,
} from "../../lib/priceHistory";

export interface PriceHistoryPeriodSelectorProps {
  period: PriceHistoryPeriod;
  onSelect: (period: PriceHistoryPeriod) => void;
}

export function PriceHistoryPeriodSelector({
  period,
  onSelect,
}: PriceHistoryPeriodSelectorProps) {
  return (
    <label className="chart-period-control">
      <span className="chart-control-label">History period</span>
      <select
        aria-label="Price history period"
        onChange={(event) =>
          onSelect(event.target.value as PriceHistoryPeriod)
        }
        value={period}
      >
        {Object.entries(PRICE_HISTORY_PERIODS).map(([value, option]) => (
          <option key={value} value={value}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );
}
