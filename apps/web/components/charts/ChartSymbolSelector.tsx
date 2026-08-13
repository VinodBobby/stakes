"use client";

export interface ChartSymbolSelectorProps {
  symbols: string[];
  selectedSymbol: string;
  onSelect: (symbol: string) => void;
}

export function ChartSymbolSelector({
  symbols,
  selectedSymbol,
  onSelect,
}: ChartSymbolSelectorProps) {
  if (symbols.length < 2) return null;

  return (
    <div className="chart-symbol-control">
      <span className="chart-symbol-control-label">View symbol</span>
      <div
        className="segmented-control"
        role="group"
        aria-label="Price chart symbol"
      >
        {symbols.map((symbol) => (
          <button
            aria-pressed={symbol === selectedSymbol}
            className={symbol === selectedSymbol ? "is-active" : undefined}
            key={symbol}
            onClick={() => onSelect(symbol)}
            type="button"
          >
            {symbol}
          </button>
        ))}
      </div>
    </div>
  );
}
