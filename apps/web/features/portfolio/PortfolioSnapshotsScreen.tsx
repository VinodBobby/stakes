import { useMemo } from "react";
import type { PortfolioHolding, PortfolioSnapshot } from "@stakes/contracts";
import { LineChart } from "../../components/charts";
import { getAllocationPct } from "../../lib/tradeDesk";
import { buildPortfolioTrendData } from "./portfolioPresentation";

type SnapshotAccount = {
  id: string;
  nickname: string;
  equity: number;
  cash: number;
  freshness: "fresh" | "stale" | "incomplete" | "missing";
  reconciliationStatus: "reconciled" | "unreconciled";
  positions: Array<{
    symbol: string;
    quantity: number;
    marketValue: number;
  }>;
};

type SnapshotRow = {
  id: string;
  accountName: string;
  totalEquity: number;
  cash: number;
  stockMarketValue: number;
  cashAllocationPct: number;
  freshness: SnapshotAccount["freshness"];
  reconciliation: SnapshotAccount["reconciliationStatus"];
  holdings: PortfolioHolding[];
  asOf: string;
};

type ReadinessItem = {
  id: string;
  label: string;
  description: string;
  status: "complete" | "pending" | "blocked";
  statusLabel: string;
};

const portfolioChartOptions = {
  rightPriceScale: { visible: false },
  timeScale: { timeVisible: false, secondsVisible: false },
  grid: { vertLines: { visible: false } },
};

const portfolioTrendSeriesOptions = { lastValueVisible: false };

export type PortfolioSnapshotsScreenProps = {
  connectedAccounts: SnapshotAccount[];
  snapshots: PortfolioSnapshot[];
  snapshotHistory: PortfolioSnapshot[];
};

const formatCurrency = (value: number) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(value);

const formatPercent = (value: number) =>
  `${new Intl.NumberFormat("en-US", {
    maximumFractionDigits: 1,
    minimumFractionDigits: 1,
  }).format(value)}%`;

const formatDate = (value: string) => {
  const dateOnlyMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  const dateValue = dateOnlyMatch
    ? new Date(
        Number(dateOnlyMatch[1]),
        Number(dateOnlyMatch[2]) - 1,
        Number(dateOnlyMatch[3]),
      )
    : new Date(value);
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(dateValue);
};

const getStockMarketValue = (account: SnapshotAccount) =>
  account.positions.reduce((total, position) => total + position.marketValue, 0);

const getNormalizedHoldings = (account: SnapshotAccount): PortfolioHolding[] => [
  ...account.positions.map((position) => ({
    holdingType: "stock" as const,
    symbol: position.symbol,
    quantity: position.quantity,
    marketValue: position.marketValue,
    allocationPct: getAllocationPct(position.marketValue, account.equity),
    averageEntryPrice: null,
    dataStatus: account.freshness,
  })),
  {
    holdingType: "cash" as const,
    symbol: "CASH",
    quantity: null,
    marketValue: account.cash,
    allocationPct: getAllocationPct(account.cash, account.equity),
    averageEntryPrice: null,
    dataStatus: account.freshness,
  },
];

function StatusChip({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: "neutral" | "good" | "warn" | "danger";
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

function ReadinessGrid({ items }: { items: ReadinessItem[] }) {
  return (
    <div className="compact-readiness-grid snapshot-reconciliation-grid">
      {items.map((item) => (
        <details className={`compact-readiness-card ${item.status}`} key={item.id}>
          <summary>
            <span className="compact-readiness-title">
              <strong>{item.label}</strong>
            </span>
            <StatusChip
              label={item.statusLabel}
              tone={item.status === "complete" ? "good" : item.status === "blocked" ? "danger" : "neutral"}
            />
          </summary>
          <p>{item.description}</p>
        </details>
      ))}
    </div>
  );
}

function PortfolioSummary({
  totalCash,
  totalEquity,
  totalStockMarketValue,
  snapshotHistory,
}: {
  totalCash: number;
  totalEquity: number;
  totalStockMarketValue: number;
  snapshotHistory: PortfolioSnapshot[];
}) {
  const trendData = useMemo(
    () => buildPortfolioTrendData(snapshotHistory),
    [snapshotHistory],
  );
  const stockAllocation = getAllocationPct(totalStockMarketValue, totalEquity);
  const cashAllocation = getAllocationPct(totalCash, totalEquity);

  return (
    <section className="portfolio-hero" aria-label="Portfolio overview">
      <div className="portfolio-hero-copy">
        <span className="portfolio-hero-label">Total equity</span>
        <strong className="portfolio-hero-value">
          {formatCurrency(totalEquity)}
        </strong>
        <div className="portfolio-hero-breakdown">
          <span className="portfolio-breakdown-item invested">
            <span className="portfolio-breakdown-dot" aria-hidden="true" />
            <span>Invested</span>
            <strong>{formatCurrency(totalStockMarketValue)}</strong>
          </span>
          <span className="portfolio-breakdown-item cash">
            <span className="portfolio-breakdown-dot" aria-hidden="true" />
            <span>Cash</span>
            <strong>{formatCurrency(totalCash)}</strong>
          </span>
        </div>
      </div>
      <div className="portfolio-chart" aria-label="Historical portfolio equity">
        {trendData.length > 1 ? (
          <LineChart
            data={trendData}
            height={168}
            chartOptions={portfolioChartOptions}
            seriesOptions={portfolioTrendSeriesOptions}
          />
        ) : (
          <p className="portfolio-chart-empty">
            {trendData.length === 1
              ? "Trend appears after another daily snapshot."
              : "Historical trend will appear as snapshots are collected."}
          </p>
        )}
      </div>
      <div className="allocation-meter" aria-label="Allocation mix">
        <div
          className="allocation-meter-bar"
          style={{
            gridTemplateColumns: `${Math.max(stockAllocation, 0.01)}fr ${Math.max(cashAllocation, 0.01)}fr`,
          }}
        >
          <span className="allocation-stock" />
          <span className="allocation-cash" />
        </div>
        <div className="allocation-meter-legend">
          <span>Stock {formatPercent(stockAllocation)}</span>
          <span>Cash {formatPercent(cashAllocation)}</span>
        </div>
      </div>
    </section>
  );
}

function HoldingAllocationList({ holdings }: { holdings: PortfolioHolding[] }) {
  const topHoldings = [...holdings]
    .sort((left, right) => right.marketValue - left.marketValue)
    .slice(0, 4);

  if (topHoldings.length === 0) {
    return <EmptyState label="No holdings available." />;
  }

  return (
    <div className="holding-list">
      {topHoldings.map((holding, index) => (
        <div className="holding-row" key={`${holding.symbol}-${index}`}>
          <div>
            <strong>{holding.symbol}</strong>
            <span>{formatCurrency(holding.marketValue)}</span>
          </div>
          <div className="holding-row-meter">
            <span style={{ width: `${Math.min(holding.allocationPct, 100)}%` }} />
          </div>
          <span>{formatPercent(holding.allocationPct)}</span>
        </div>
      ))}
    </div>
  );
}

export function PortfolioSnapshotsScreen({
  connectedAccounts,
  snapshots: apiSnapshots,
  snapshotHistory,
}: PortfolioSnapshotsScreenProps) {
  const hasPersistedSnapshots = apiSnapshots.length > 0;
  const snapshots: SnapshotRow[] = hasPersistedSnapshots
    ? apiSnapshots.map((snapshot) => ({
        id: snapshot.id,
        accountName:
          connectedAccounts.find((account) => account.id === snapshot.connectedFinancialAccountId)?.nickname ??
          snapshot.connectedFinancialAccountId,
        totalEquity: snapshot.totalEquity,
        cash: snapshot.cashBalance,
        stockMarketValue: snapshot.stockMarketValue,
        cashAllocationPct: snapshot.cashAllocationPct,
        freshness: snapshot.freshnessStatus,
        reconciliation: snapshot.reconciliationStatus,
        holdings: snapshot.holdings,
        asOf: snapshot.asOf,
      }))
    : connectedAccounts.map((account) => ({
        id: `snap-${account.id}`,
        accountName: account.nickname,
        totalEquity: account.equity,
        cash: account.cash,
        stockMarketValue: getStockMarketValue(account),
        cashAllocationPct: getAllocationPct(account.cash, account.equity),
        freshness: account.freshness,
        reconciliation: account.reconciliationStatus,
        holdings: getNormalizedHoldings(account),
        asOf: "2026-05-13T15:20:00Z",
      }));
  const totalEquity = snapshots.reduce((total, snapshot) => total + snapshot.totalEquity, 0);
  const totalCash = snapshots.reduce((total, snapshot) => total + snapshot.cash, 0);
  const totalStockMarketValue = snapshots.reduce(
    (total, snapshot) => total + snapshot.stockMarketValue,
    0,
  );
  const snapshotHoldings = snapshots.flatMap((snapshot) => snapshot.holdings);
  const staleSnapshots = snapshots.filter((snapshot) => snapshot.freshness !== "fresh");
  const unreconciledSnapshots = snapshots.filter(
    (snapshot) => snapshot.reconciliation !== "reconciled",
  );
  const staleHoldings = snapshotHoldings.filter((holding) => holding.dataStatus !== "fresh");
  const latestSnapshotAsOf = snapshots.length > 0
    ? snapshots.map((snapshot) => snapshot.asOf).sort().at(-1)
    : undefined;
  const snapshotCoverageComplete =
    connectedAccounts.length > 0 && snapshots.length >= connectedAccounts.length;
  const readinessItems: ReadinessItem[] = [
    {
      id: "coverage",
      label: "Account coverage",
      description: snapshotCoverageComplete
        ? `${snapshots.length} snapshot${snapshots.length === 1 ? "" : "s"} cover ${connectedAccounts.length} connected account${connectedAccounts.length === 1 ? "" : "s"}.`
        : "Connect and sync accounts before relying on portfolio totals.",
      status: snapshotCoverageComplete ? (hasPersistedSnapshots ? "complete" : "pending") : "blocked",
      statusLabel: snapshotCoverageComplete ? (hasPersistedSnapshots ? "covered" : "derived") : "missing",
    },
    {
      id: "freshness",
      label: "Freshness",
      description: staleSnapshots.length === 0
        ? latestSnapshotAsOf
          ? `Latest snapshot timestamp is ${formatDate(latestSnapshotAsOf)}.`
          : "No snapshot timestamp is available yet."
        : `${staleSnapshots.length} account snapshot${staleSnapshots.length === 1 ? "" : "s"} need a fresh sync.`,
      status: staleSnapshots.length === 0 ? "complete" : "blocked",
      statusLabel: staleSnapshots.length === 0 ? "fresh" : `${staleSnapshots.length} stale`,
    },
    {
      id: "reconciliation",
      label: "Reconciliation",
      description: unreconciledSnapshots.length === 0
        ? "All visible snapshots are reconciled against the account state."
        : `${unreconciledSnapshots.map((snapshot) => snapshot.accountName).join(", ")} need reconciliation review.`,
      status: unreconciledSnapshots.length === 0 ? "complete" : "blocked",
      statusLabel: unreconciledSnapshots.length === 0 ? "reconciled" : `${unreconciledSnapshots.length} open`,
    },
    {
      id: "holdings",
      label: "Holding rows",
      description: staleHoldings.length === 0
        ? `${snapshotHoldings.length} holding row${snapshotHoldings.length === 1 ? "" : "s"} are fresh.`
        : `${staleHoldings.length} holding row${staleHoldings.length === 1 ? "" : "s"} need provider refresh.`,
      status: staleHoldings.length === 0 ? "complete" : "pending",
      statusLabel: staleHoldings.length === 0 ? "fresh" : `${staleHoldings.length} stale`,
    },
  ];
  const blockerCount = readinessItems.filter((item) => item.status === "blocked").length;
  const readyCount = readinessItems.filter((item) => item.status === "complete").length;

  return (
    <div className="stack">
      <PortfolioSummary
        totalCash={totalCash}
        totalEquity={totalEquity}
        totalStockMarketValue={totalStockMarketValue}
        snapshotHistory={snapshotHistory}
      />
      <div className="summary-grid portfolio-metrics">
        <Metric label="Equity" value={formatCurrency(totalEquity)} />
        <Metric label="Invested" value={formatCurrency(totalStockMarketValue)} />
        <Metric label="Cash" value={formatCurrency(totalCash)} />
        <Metric label="Cash allocation" value={formatPercent(getAllocationPct(totalCash, totalEquity))} />
      </div>
      <section className="surface">
        <div className="panel-heading">
          <div>
            <h3>Reconciliation Summary</h3>
            <p className="body-copy">Check whether snapshot coverage, freshness, reconciliation, and holding rows are ready for decisions.</p>
          </div>
          <div className="status-stack">
            <StatusChip label={`${readyCount}/${readinessItems.length} ready`} tone={readyCount === readinessItems.length ? "good" : "neutral"} />
            <StatusChip label={`${blockerCount} blockers`} tone={blockerCount > 0 ? "danger" : "good"} />
          </div>
        </div>
        <ReadinessGrid items={readinessItems} />
      </section>
      <section className="surface">
        <div className="panel-heading">
          <h3>Largest Holdings</h3>
          <span className="step-indicator">{snapshotHoldings.length} rows</span>
        </div>
        <HoldingAllocationList holdings={snapshotHoldings} />
      </section>
      <section className="surface">
        <h3>Snapshot Timeline</h3>
        <div className="table snapshot-table">
          <div className="table-row table-head"><span>Account</span><span>Equity</span><span>Cash</span><span>Cash %</span><span>Freshness</span><span>Reconciled</span></div>
          {snapshots.map((snapshot) => (
            <div className="table-row" key={snapshot.id}>
              <span>{snapshot.accountName}</span><span>{formatCurrency(snapshot.totalEquity)}</span><span>{formatCurrency(snapshot.cash)}</span><span>{formatPercent(snapshot.cashAllocationPct)}</span>
              <span><StatusChip label={snapshot.freshness} tone={snapshot.freshness === "fresh" ? "good" : "warn"} /></span>
              <span><StatusChip label={snapshot.reconciliation} tone={snapshot.reconciliation === "reconciled" ? "good" : "warn"} /></span>
            </div>
          ))}
        </div>
      </section>
      <section className="surface">
        <h3>Holdings Detail</h3>
        <p className="body-copy">Cash is shown as a first-class holding, with the newest allocation state visible before the full detail table.</p>
        <div className="table positions portfolio-table">
          <div className="table-row table-head"><span>Account</span><span>Symbol</span><span>Qty</span><span>Value</span><span>Alloc</span><span>Status</span></div>
          {snapshots.flatMap((snapshot) => snapshot.holdings.map((holding) => (
            <div className="table-row" key={`${snapshot.id}-${holding.symbol}`}>
              <span>{snapshot.accountName}</span><span>{holding.symbol}</span><span>{holding.quantity ?? "—"}</span><span>{formatCurrency(holding.marketValue)}</span><span>{formatPercent(holding.allocationPct)}</span>
              <span><StatusChip label={holding.dataStatus} tone={holding.dataStatus === "fresh" ? "good" : "warn"} /></span>
            </div>
          )))}
        </div>
      </section>
    </div>
  );
}
