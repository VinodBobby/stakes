import type { ScanRun } from "@stakes/contracts";
import {
  DataLabelChip,
  DecisionSupportNotice,
  EmptyState,
  Metric,
  StatusChip,
} from "./RecommendationStates";
import {
  EMPTY_VALUE,
  feedLabel,
  formatCompactMoney,
  formatFilterValue,
  formatMoney,
  formatNumber,
  formatPercent,
  formatSessionDate,
  formatTimestamp,
  humanizeCode,
  scanStatusNotice,
} from "./recommendationPresentation";

const CANDIDATE_COLUMNS = [
  "Rank",
  "Symbol",
  "Setup",
  "RS vs SPY (60d)",
  "RS %ile",
  "R/R to T1",
  "ATR %",
  "Avg $ vol (20d)",
  "Event",
  "Close",
  "Entry zone",
  "Invalidation",
  "Feed",
];

const candidateGrid = {
  gridTemplateColumns: `0.45fr 0.75fr 1fr repeat(${CANDIDATE_COLUMNS.length - 3}, minmax(0, 1fr))`,
  minWidth: 960,
};

function ExclusionSummary({ scan }: { scan: ScanRun }) {
  const counts = new Map<string, number>();
  for (const exclusion of scan.exclusions) {
    counts.set(exclusion.reasonCode, (counts.get(exclusion.reasonCode) ?? 0) + 1);
  }
  const entries = [...counts.entries()].sort(([, a], [, b]) => b - a);
  return (
    <div className="table compact">
      {entries.map(([code, count]) => (
        <div className="table-row" key={code}>
          <span>{humanizeCode(code)}</span>
          <span>
            <strong>{count}</strong>
          </span>
          <span>
            {scan.exclusions
              .filter((exclusion) => exclusion.reasonCode === code)
              .map((exclusion) => exclusion.symbol)
              .join(", ")}
          </span>
        </div>
      ))}
    </div>
  );
}

export function DailyScanScreen({ scan }: { scan: ScanRun }) {
  const notice = scanStatusNotice(scan);
  const filters = Object.entries(scan.filters);

  return (
    <div className="stack">
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h2>Daily scan for {formatSessionDate(scan.sessionDate)}</h2>
            <p className="body-copy">
              Rule-based screen of the {humanizeCode(scan.universeId)} universe. Candidates are
              ranked by the listed columns in order; there is no composite score.
            </p>
          </div>
          <StatusChip
            label={scan.status}
            tone={scan.status === "completed" ? "good" : scan.status === "failed" ? "danger" : "neutral"}
          />
        </div>
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
          <DataLabelChip label={feedLabel(scan.feed)} />
        </div>
        {notice && <p className="body-copy">{notice}</p>}
        <div className="summary-grid">
          <Metric label="Market regime" value={scan.regime ? humanizeCode(scan.regime) : "not reported"} />
          <Metric label="Universe size" value={formatNumber(scan.universeSize, 0)} />
          <Metric label="Matches" value={formatNumber(scan.matchCount, 0)} />
          <Metric label="Candidates" value={String(scan.candidates.length)} />
          <Metric label="Finalists" value={String(scan.finalists.length)} />
          <Metric label="Exclusions" value={String(scan.exclusions.length)} />
        </div>
        <p className="body-copy" style={{ color: "var(--muted)" }}>
          Completed {formatTimestamp(scan.completedAt)}
        </p>
      </section>

      <section className="surface">
        <h3>Filters applied</h3>
        {filters.length === 0 ? (
          <EmptyState label="This scan did not record its filters." />
        ) : (
          <div className="summary-grid">
            {filters.map(([name, value]) => (
              <Metric key={name} label={humanizeCode(name)} value={formatFilterValue(value)} />
            ))}
          </div>
        )}
      </section>

      <section className="surface">
        <h3>Exclusions</h3>
        {scan.exclusions.length === 0 ? (
          <EmptyState label="No symbols were excluded." />
        ) : (
          <ExclusionSummary scan={scan} />
        )}
      </section>

      <section className="surface">
        <div className="panel-heading">
          <h3>Ranked candidates</h3>
          <span className="step-indicator">{scan.candidates.length} symbols</span>
        </div>
        {scan.candidates.length === 0 ? (
          <EmptyState label="No candidates passed the filters in this scan." />
        ) : (
          <div className="table">
            <div className="table-row table-head" style={candidateGrid}>
              {CANDIDATE_COLUMNS.map((column) => (
                <span key={column}>{column}</span>
              ))}
            </div>
            {scan.candidates.map((candidate) => (
              <div className="table-row" key={candidate.symbol} style={candidateGrid}>
                <span>{candidate.rank}</span>
                <span>
                  <strong>{candidate.symbol}</strong>
                </span>
                <span>{candidate.setupPresent ? humanizeCode(candidate.setupType) : "no setup"}</span>
                <span>{formatNumber(candidate.rsSpy60)}</span>
                <span>{formatPercent(candidate.rsSpy60Percentile, 0)}</span>
                <span>{formatNumber(candidate.rewardRiskToT1)}</span>
                <span>{formatPercent(candidate.atrPct, 2)}</span>
                <span title={`Liquidity basis: ${humanizeCode(candidate.liquidityBasis)}`}>
                  {formatCompactMoney(candidate.avgDollarVolume20)}
                </span>
                <span>
                  {candidate.eventFlag === "NONE"
                    ? "clear"
                    : candidate.eventFlag === "NOT_CONFIGURED"
                      ? "not checked"
                      : humanizeCode(candidate.eventFlag)}
                </span>
                <span>{formatMoney(candidate.close)}</span>
                <span>
                  {formatMoney(candidate.entryLow)} to {formatMoney(candidate.entryHigh)}
                </span>
                <span>{formatMoney(candidate.invalidationPrice)}</span>
                <span>{candidate.feed === "iex" ? "IEX" : candidate.feed || EMPTY_VALUE}</span>
              </div>
            ))}
          </div>
        )}
        {scan.candidates.some((candidate) => candidate.feed === "iex") && (
          <p className="body-copy" style={{ color: "var(--muted)" }}>
            IEX rows use IEX-only volume, a fraction of consolidated market volume, so liquidity
            figures are approximate.
          </p>
        )}
      </section>

      <section className="surface">
        <h3>Finalists</h3>
        {scan.finalists.length === 0 ? (
          <EmptyState label="No finalists were sent for a trade-call check." />
        ) : (
          <>
            <p className="body-copy">Sent for a verified trade-call check.</p>
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              {scan.finalists.map((symbol) => (
                <StatusChip key={symbol} label={symbol} />
              ))}
            </div>
          </>
        )}
        <DecisionSupportNotice />
      </section>
    </div>
  );
}
