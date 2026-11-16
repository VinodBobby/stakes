import type { PortfolioSnapshot } from "@stakes/contracts";

type PortfolioTrendPoint = {
  time: string;
  value: number;
};

export function buildPortfolioTrendData(
  snapshots: PortfolioSnapshot[],
): PortfolioTrendPoint[] {
  const dailySnapshotsByAccount = new Map<
    string,
    Map<string, PortfolioSnapshot>
  >();

  for (const snapshot of snapshots) {
    const date = new Date(snapshot.asOf).toISOString().slice(0, 10);
    const accountSnapshots =
      dailySnapshotsByAccount.get(snapshot.connectedFinancialAccountId) ??
      new Map<string, PortfolioSnapshot>();
    const previous = accountSnapshots.get(date);

    if (!previous || Date.parse(snapshot.asOf) >= Date.parse(previous.asOf)) {
      accountSnapshots.set(date, snapshot);
    }
    dailySnapshotsByAccount.set(
      snapshot.connectedFinancialAccountId,
      accountSnapshots,
    );
  }

  const accountHistory = [...dailySnapshotsByAccount.values()].map((daily) =>
    [...daily.entries()]
      .map(([date, snapshot]) => ({ date, snapshot }))
      .sort((left, right) => left.date.localeCompare(right.date)),
  );
  if (accountHistory.length === 0) {
    return [];
  }

  const firstCompleteDate = accountHistory.reduce(
    (latestFirstDate, history) =>
      history[0].date > latestFirstDate ? history[0].date : latestFirstDate,
    accountHistory[0][0].date,
  );
  const dates = [
    ...new Set(
      accountHistory.flatMap((history) => history.map((point) => point.date)),
    ),
  ]
    .filter((date) => date >= firstCompleteDate)
    .sort();

  return dates.map((date) => ({
    time: date,
    value: accountHistory.reduce((total, history) => {
      const latest = history.filter((point) => point.date <= date).at(-1);
      return total + (latest?.snapshot.totalEquity ?? 0);
    }, 0),
  }));
}
