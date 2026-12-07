export type PriceHistoryRange = {
  startDate: string;
  endDate: string;
};

export const PRICE_HISTORY_PERIODS = {
  "1M": { label: "1 month", months: 1 },
  "3M": { label: "3 months", months: 3 },
  "6M": { label: "6 months", months: 6 },
  "1Y": { label: "1 year", months: 12 },
  "2Y": { label: "2 years", months: 24 },
} as const;

export type PriceHistoryPeriod = keyof typeof PRICE_HISTORY_PERIODS;

export function marketDateOnly(value: string) {
  return value.match(/^\d{4}-\d{2}-\d{2}/)?.[0] ?? "";
}

function shiftMarketDate(value: string, days: number) {
  const date = new Date(`${value}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

function newYorkDate(value: Date) {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(value);
  return ["year", "month", "day"]
    .map((type) => parts.find((part) => part.type === type)?.value)
    .join("-");
}

function priceHistoryRangeEnding(
  endDate: string,
  period: PriceHistoryPeriod,
): PriceHistoryRange {
  const end = new Date(`${endDate}T00:00:00Z`);
  const endDay = end.getUTCDate();
  end.setUTCDate(1);
  end.setUTCMonth(end.getUTCMonth() - PRICE_HISTORY_PERIODS[period].months);
  const lastDayOfStartMonth = new Date(
    Date.UTC(end.getUTCFullYear(), end.getUTCMonth() + 1, 0),
  ).getUTCDate();
  end.setUTCDate(Math.min(endDay, lastDayOfStartMonth));

  return { startDate: end.toISOString().slice(0, 10), endDate };
}

export function decisionPriceHistoryRange(
  evaluatedAt: string,
  period: PriceHistoryPeriod = "2Y",
): PriceHistoryRange | null {
  const timestampDate = marketDateOnly(evaluatedAt);
  const parsedTimestampDate = new Date(`${timestampDate}T00:00:00Z`);
  const evaluatedAtDate = new Date(evaluatedAt);
  if (
    !timestampDate ||
    Number.isNaN(parsedTimestampDate.getTime()) ||
    parsedTimestampDate.toISOString().slice(0, 10) !== timestampDate ||
    Number.isNaN(evaluatedAtDate.getTime())
  ) {
    return null;
  }

  const decisionDate = newYorkDate(evaluatedAtDate);
  const endDate = shiftMarketDate(decisionDate, -1);
  return priceHistoryRangeEnding(endDate, period);
}

export function paperOrderPriceHistoryRange(
  period: PriceHistoryPeriod = "1Y",
  now: Date = new Date(),
): PriceHistoryRange {
  const endDate = shiftMarketDate(newYorkDate(now), -1);

  return priceHistoryRangeEnding(endDate, period);
}
