import type { ScanRun } from "@stakes/contracts";

type DailyScanScreenProps = {
  scan: ScanRun | null;
  loading: boolean;
};

const formatCurrency = (value: number) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(value);

const formatPercent = (value: number, decimals = 1) =>
  `${new Intl.NumberFormat("en-US", {
    maximumFractionDigits: decimals,
    minimumFractionDigits: decimals,
  }).format(value)}%`;

const formatRatio = (value: number) =>
  new Intl.NumberFormat("en-US", {
    maximumFractionDigits: 2,
    minimumFractionDigits: 1,
  }).format(value);

const formatDate = (value: string) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  const dateValue = match
    ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
    : new Date(value);
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(dateValue);
};

function StatusChip({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: "neutral" | "good" | "warn";
}) {
  return (
    <span className={`status-chip ${tone}`}>
      <span aria-hidden="true" className="status-chip-dot" />
      {label}
    </span>
  );
}

function EmptyState({ label }: { label: string }) {
  return <div className="empty-state">{label}</div>;
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function ExclusionSummary({ scan }: { scan: ScanRun }) {
  const exclusionCounts = scan.exclusions.reduce(
    (acc, exclusion) => {
      acc[exclusion.reasonCode] = (acc[exclusion.reasonCode] || 0) + 1;
      return acc;
    },
    {} as Record<string, number>,
  );

  const exclusionEntries = Object.entries(exclusionCounts).sort(
    ([, a], [, b]) => b - a,
  );

  if (exclusionEntries.length === 0) {
    return <EmptyState label="No exclusions." />;
  }

  return (
    <div className="exclusion-summary">
      {exclusionEntries.map(([code, count]) => (
        <div key={code} className="exclusion-row">
          <span>{code.toLowerCase().replace(/_/g, " ")}</span>
          <strong>{count}</strong>
        </div>
      ))}
    </div>
  );
}

export function DailyScanScreen({ scan, loading }: DailyScanScreenProps) {
  if (loading) {
    return <div className="stack"><EmptyState label="Loading scan..." /></div>;
  }

  if (!scan) {
    return (
      <div className="stack">
        <EmptyState label="No scan data available. Run a daily scan to see recommendations." />
      </div>
    );
  }

  const regimeLabel = scan.regime ?? "unknown";
  const dataFeedLabel = scan.feed
    ? scan.feed === "iex"
      ? "IEX (demo data, limited volume)"
      : scan.feed
    : "unknown feed";

  const candidateCount = scan.candidates.length;
  const finalistCount = scan.finalists.length;

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h2>Daily Scan — {formatDate(scan.sessionDate)}</h2>
            <p className="body-copy">
              Market regime, universe size, filters, match count, exclusions, and ranked candidates.
            </p>
          </div>
          <StatusChip
            label={scan.status}
            tone={
              scan.status === "completed"
                ? "good"
                : scan.status === "failed"
                  ? "warn"
                  : "neutral"
            }
          />
        </div>
        <div className="summary-grid">
          <Metric label="Regime" value={regimeLabel} />
          <Metric
            label="Universe size"
            value={scan.universeSize !== null ? String(scan.universeSize) : "—"}
          />
          <Metric
            label="Match count"
            value={scan.matchCount !== null ? String(scan.matchCount) : "—"}
          />
          <Metric label="Candidates" value={String(candidateCount)} />
          <Metric label="Finalists" value={String(finalistCount)} />
          <Metric label="Exclusions" value={String(scan.exclusions.length)} />
        </div>
        <div className="body-copy" style={{ fontSize: "0.875rem", color: "var(--text-muted)" }}>
          Data feed: {dataFeedLabel}
        </div>
      </section>

      {scan.exclusions.length > 0 && (
        <section className="surface">
          <h3>Exclusion Summary</h3>
          <ExclusionSummary scan={scan} />
        </section>
      )}

      <section className="surface">
        <div className="panel-heading">
          <h3>Ranked Candidates</h3>
          <span className="step-indicator">{candidateCount} symbols</span>
        </div>
        {candidateCount === 0 ? (
          <EmptyState label="No candidates matched the filters." />
        ) : (
          <div className="table scan-candidates">
            <div className="table-row table-head">
              <span>Rank</span>
              <span>Symbol</span>
              <span>Setup</span>
              <span>RS %ile</span>
              <span>R/R to T1</span>
              <span>ATR %</span>
              <span>Vol ($)</span>
              <span>Event</span>
              <span>Close</span>
              <span>Entry</span>
              <span>Stop</span>
              <span>Feed</span>
            </div>
            {scan.candidates.map((candidate) => (
              <div key={candidate.symbol} className="table-row">
                <span>{candidate.rank}</span>
                <span>
                  <strong>{candidate.symbol}</strong>
                </span>
                <span>{candidate.setupPresent ? candidate.setupType : "—"}</span>
                <span>
                  {candidate.rsSpy60Percentile !== null
                    ? formatPercent(candidate.rsSpy60Percentile, 0)
                    : "—"}
                </span>
                <span>
                  {candidate.rewardRiskToT1 !== null
                    ? formatRatio(candidate.rewardRiskToT1)
                    : "—"}
                </span>
                <span>{formatPercent(candidate.atrPct, 2)}</span>
                <span>{formatCurrency(candidate.avgDollarVolume20)}</span>
                <span>
                  {candidate.eventFlag === "NONE" ? (
                    "clear"
                  ) : candidate.eventFlag === "NOT_CONFIGURED" ? (
                    <span style={{ color: "var(--text-muted)" }}>not configured</span>
                  ) : (
                    <span style={{ color: "var(--warning)" }}>
                      {candidate.eventFlag.toLowerCase().replace(/_/g, " ")}
                    </span>
                  )}
                </span>
                <span>{formatCurrency(candidate.close)}</span>
                <span>
                  {formatCurrency(candidate.entryLow)}–{formatCurrency(candidate.entryHigh)}
                </span>
                <span>{formatCurrency(candidate.invalidationPrice)}</span>
                <span>
                  {candidate.feed === "iex" ? (
                    <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                      IEX
                    </span>
                  ) : (
                    candidate.feed
                  )}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      {scan.finalists.length > 0 && (
        <section className="surface">
          <div className="panel-heading">
            <h3>Finalists</h3>
            <p className="body-copy">
              These candidates were sent for verified trade-call generation.
            </p>
          </div>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            {scan.finalists.map((symbol) => (
              <span key={symbol} className="status-chip">
                {symbol}
              </span>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
