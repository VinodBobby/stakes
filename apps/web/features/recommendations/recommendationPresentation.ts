import type {
  RepositionProposal,
  RepositionProposedAction,
  ScanRun,
  TradeCall,
  TradeCallConfidenceLabel,
  TradeCallRiskLabel,
  TradeCallSource,
} from "@stakes/contracts";

export const EMPTY_VALUE = "—";

export type Tone = "neutral" | "good" | "warn" | "danger";

export type DataLabel = { text: string; tone: Tone };

const isFiniteNumber = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

export function formatMoney(
  value: number | null | undefined,
  maximumFractionDigits = 2,
): string {
  if (!isFiniteNumber(value)) {
    return EMPTY_VALUE;
  }
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits,
    minimumFractionDigits: Math.min(2, maximumFractionDigits),
  }).format(value);
}

export function formatCompactMoney(value: number | null | undefined): string {
  if (!isFiniteNumber(value)) {
    return EMPTY_VALUE;
  }
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(value);
}

export function formatPercent(
  value: number | null | undefined,
  decimals = 1,
): string {
  if (!isFiniteNumber(value)) {
    return EMPTY_VALUE;
  }
  return `${new Intl.NumberFormat("en-US", {
    maximumFractionDigits: decimals,
    minimumFractionDigits: decimals,
  }).format(value)}%`;
}

export function formatNumber(
  value: number | null | undefined,
  decimals = 2,
): string {
  if (!isFiniteNumber(value)) {
    return EMPTY_VALUE;
  }
  return new Intl.NumberFormat("en-US", {
    maximumFractionDigits: decimals,
  }).format(value);
}

export function formatSessionDate(value: string | null | undefined): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value ?? "");
  if (!match) {
    return EMPTY_VALUE;
  }
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
}

export function formatTimestamp(value: string | null | undefined): string {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) {
    return EMPTY_VALUE;
  }
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  }).format(date);
}

/** `PRICE_BELOW_MIN` and `minAvgDollarVolume20` both become plain words. */
export function humanizeCode(code: string | null | undefined): string {
  if (!code) {
    return EMPTY_VALUE;
  }
  return code
    .replace(/([a-z])([A-Z0-9])/g, "$1 $2")
    .replace(/_/g, " ")
    .toLowerCase();
}

const PLAN_EVENT_REASON_LABELS: Record<string, string> = {
  PRE_OPEN_ENTERED_ENTRY_ZONE: "pre-open quote inside the entry zone",
  PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE: "pre-open quote gapped above the entry zone",
  PRE_OPEN_BELOW_INVALIDATION: "pre-open quote below invalidation",
  PRE_OPEN_PLAN_EXPIRED: "plan expired before the open",
};

export function planEventReasonLabel(code: string | null | undefined): string {
  return (code && PLAN_EVENT_REASON_LABELS[code]) || humanizeCode(code);
}

export function formatFilterValue(value: unknown): string {
  if (isFiniteNumber(value)) {
    return formatNumber(value);
  }
  if (typeof value === "string" && value) {
    return value;
  }
  if (typeof value === "boolean") {
    return value ? "yes" : "no";
  }
  return EMPTY_VALUE;
}

export function feedLabel(feed: string | null | undefined): DataLabel {
  switch (feed) {
    case "iex":
      return { text: "IEX feed: partial-market volume", tone: "warn" };
    case "static":
      return { text: "Demo data: static fixture", tone: "warn" };
    case "sip":
      return { text: "SIP feed", tone: "neutral" };
    case null:
    case undefined:
    case "":
      return { text: "Feed not reported", tone: "warn" };
    default:
      return { text: `${feed} feed`, tone: "neutral" };
  }
}

export function isDemoSource(source: TradeCallSource): boolean {
  return source.source === "DEMO_FIXTURE" || source.feed === "static";
}

export function sourceLabel(source: TradeCallSource): string {
  return isDemoSource(source) ? "Demo fixture" : humanizeCode(source.source);
}

/** The feed shared by the call's market sources, or null when none report one. */
export function tradeCallFeed(tradeCall: TradeCall): string | null {
  return tradeCall.sources.find((source) => source.feed)?.feed ?? null;
}

export function riskLabelText(label: TradeCallRiskLabel | null | undefined): string {
  return label ? `${label} risk` : "risk label unavailable";
}

export function confidenceLabelText(
  label: TradeCallConfidenceLabel | null | undefined,
): string {
  return label ? `${label} confidence` : "confidence label unavailable";
}

export function proposalCanPreview(proposal: RepositionProposal): boolean {
  const action = proposal.proposedAction;
  return (
    proposal.status === "open" &&
    action.action !== "none" &&
    action.side !== null &&
    action.targetWeightPct !== null
  );
}

export function describeProposedAction(action: RepositionProposedAction): string {
  if (action.action === "none") {
    return "No trade proposed";
  }
  const verb = action.action === "buy" ? "Buy" : "Sell";
  const size = isFiniteNumber(action.notional)
    ? `about ${formatMoney(action.notional)}`
    : "size unavailable";
  const target = isFiniteNumber(action.targetWeightPct)
    ? ` toward ${formatPercent(action.targetWeightPct)} weight`
    : "";
  const shares = isFiniteNumber(action.quantityEstimate)
    ? ` (est. ${formatNumber(action.quantityEstimate)} shares)`
    : "";
  return `${verb} ${size}${target}${shares}`;
}

export function taxGateLabel(proposal: RepositionProposal): DataLabel {
  if (!proposal.taxGate) {
    return { text: "No sale, not required", tone: "neutral" };
  }
  return proposal.taxGate.status === "complete"
    ? { text: "Complete", tone: "good" }
    : { text: "Conditional: inputs missing", tone: "warn" };
}

export function scanStatusNotice(scan: ScanRun): string | null {
  if (scan.status === "queued" || scan.status === "running") {
    return "This scan has not finished yet. Candidates appear when it completes.";
  }
  if (scan.status === "failed") {
    return `This scan failed (${humanizeCode(scan.errorCode)}). No candidates are available for this session.`;
  }
  return null;
}

export function requestErrorMessage(error: unknown): string {
  if (error instanceof TypeError) {
    return "Could not reach the Stakes API.";
  }
  if (error instanceof Error && error.message) {
    return /^[A-Z0-9_]+$/.test(error.message)
      ? `The API declined the request: ${humanizeCode(error.message)}.`
      : error.message;
  }
  return "The request failed.";
}
