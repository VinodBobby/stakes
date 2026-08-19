type ConnectedFinancialAccountKind =
  | "paper"
  | "live_read_only"
  | "live_executable";
type PortfolioProviderEnvironment = "paper" | "live_read_only" | "manual";
type PortfolioHolding = { symbol: string; marketValue: number };
type PortfolioSnapshot = {
  connectedFinancialAccountId: string;
  asOf: string;
};

export type TradeDeskEnvironment =
  | ConnectedFinancialAccountKind
  | PortfolioProviderEnvironment
  | "live";

export type TradeDeskAccountReference = { id: string; nickname: string };

type SnapshotIdentity = Pick<
  PortfolioSnapshot,
  "connectedFinancialAccountId" | "asOf"
>;

export const getAllocationPct = (marketValue: number, totalEquity: number) => {
  if (totalEquity <= 0) {
    return 0;
  }
  return (marketValue / totalEquity) * 100;
};

export function getTradeDeskSnapshotCoverage<T extends SnapshotIdentity>(
  accounts: readonly TradeDeskAccountReference[],
  snapshots: readonly T[],
) {
  const accountIds = new Set(accounts.map((account) => account.id));
  const currentSnapshotsByAccount = new Map<string, T>();
  for (const snapshot of snapshots) {
    if (!accountIds.has(snapshot.connectedFinancialAccountId)) {
      continue;
    }
    const currentSnapshot = currentSnapshotsByAccount.get(
      snapshot.connectedFinancialAccountId,
    );
    if (
      !currentSnapshot ||
      new Date(snapshot.asOf).getTime() > new Date(currentSnapshot.asOf).getTime()
    ) {
      currentSnapshotsByAccount.set(
        snapshot.connectedFinancialAccountId,
        snapshot,
      );
    }
  }

  const currentSnapshots = [...currentSnapshotsByAccount.values()];
  const incomplete = accounts.some(
    (account) => !currentSnapshotsByAccount.has(account.id),
  );

  return {
    currentSnapshots,
    currentSnapshotsByAccount,
    incomplete,
    complete: accounts.length > 0 && !incomplete,
  };
}

export function getTradeDeskAllocationBySymbol(
  holdings: readonly Pick<PortfolioHolding, "symbol" | "marketValue">[],
  currentEquity: number,
  coverageComplete: boolean,
) {
  const marketValueBySymbol = new Map<string, number>();
  for (const holding of holdings) {
    marketValueBySymbol.set(
      holding.symbol,
      (marketValueBySymbol.get(holding.symbol) ?? 0) + holding.marketValue,
    );
  }

  return new Map(
    [...marketValueBySymbol].map(([symbol, marketValue]) => [
      symbol,
      coverageComplete ? getAllocationPct(marketValue, currentEquity) : null,
    ]),
  );
}

export function getTradeDeskEnvironmentLabel(
  environment: TradeDeskEnvironment,
) {
  if (environment === "paper") {
    return "Paper";
  }
  if (environment === "live_read_only") {
    return "Live · read-only";
  }
  if (environment === "live_executable") {
    return "Live · executable";
  }
  if (environment === "live") {
    return "Live · read-only";
  }
  return "Manual";
}

export function getTradeDeskOrderSource(
  provider: string,
  connectedFinancialAccountId: string,
  accountNames: ReadonlyMap<string, string>,
) {
  return `${provider} · ${accountNames.get(connectedFinancialAccountId) ?? connectedFinancialAccountId}`;
}
