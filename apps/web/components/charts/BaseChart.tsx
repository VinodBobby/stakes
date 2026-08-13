"use client";

import {
  createChart,
  type IChartApi,
  type DeepPartial,
  type ChartOptions,
  type Time,
  ColorType,
} from "lightweight-charts";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { getThemeFontFamily, getThemeFontSize } from "./theme";

export interface BaseChartProps {
  height?: number;
  label?: string;
  loading?: boolean;
  error?: string;
  empty?: boolean;
  emptyMessage?: string;
  children?: (chart: IChartApi) => ReactNode;
  options?: DeepPartial<ChartOptions>;
}

const defaultChartOptions: DeepPartial<ChartOptions> = {
  layout: {
    background: { type: ColorType.Solid, color: "transparent" },
    textColor: "#5e534a",
    attributionLogo: false,
  },
  grid: {
    vertLines: { color: "rgba(218, 215, 208, 0.5)" },
    horzLines: { color: "rgba(218, 215, 208, 0.5)" },
  },
  crosshair: {
    vertLine: {
      color: "#5e534a",
      width: 1,
      style: 2,
      labelBackgroundColor: "#5e534a",
    },
    horzLine: {
      color: "#5e534a",
      width: 1,
      style: 2,
      labelBackgroundColor: "#5e534a",
    },
  },
  timeScale: {
    borderColor: "#dad7d0",
    timeVisible: true,
    secondsVisible: false,
  },
  rightPriceScale: {
    borderColor: "#dad7d0",
  },
  handleScale: {
    axisPressedMouseMove: true,
  },
  handleScroll: {
    mouseWheel: true,
    pressedMouseMove: true,
    horzTouchDrag: true,
    vertTouchDrag: true,
  },
};

export function BaseChart({
  height = 300,
  label,
  loading,
  error,
  empty,
  emptyMessage = "No data available",
  children,
  options,
}: BaseChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const [chartReady, setChartReady] = useState(false);

  useEffect(() => {
    if (loading || error || empty) {
      setChartReady(false);
      return;
    }

    if (!containerRef.current) return;

    const width = containerRef.current.clientWidth;
    const chart = createChart(containerRef.current, {
      ...defaultChartOptions,
      ...options,
      layout: {
        ...defaultChartOptions.layout,
        ...options?.layout,
        fontFamily: getThemeFontFamily(),
        fontSize: getThemeFontSize("xs"),
      },
      width,
      height,
    });

    chartRef.current = chart;
    setChartReady(true);

    const handleResize = () => {
      if (containerRef.current) {
        chart.applyOptions({ width: containerRef.current.clientWidth });
      }
    };

    const resizeObserver = new ResizeObserver(handleResize);
    resizeObserver.observe(containerRef.current);

    return () => {
      resizeObserver.disconnect();
      chart.remove();
      chartRef.current = null;
      setChartReady(false);
    };
  }, [height, loading, error, empty, options]);

  if (loading) {
    return (
      <div className="chart-wrapper">
        <ChartContextLabel label={label} />
        <div className="chart-container chart-loading" style={{ height }}>
          <div className="chart-skeleton" />
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="chart-wrapper">
        <ChartContextLabel label={label} />
        <div className="chart-container chart-error" style={{ height }}>
          <span>{error}</span>
        </div>
      </div>
    );
  }

  if (empty) {
    return (
      <div className="chart-wrapper">
        <ChartContextLabel label={label} />
        <div className="chart-container chart-empty" style={{ height }}>
          <span>{emptyMessage}</span>
        </div>
      </div>
    );
  }

  return (
    <div className="chart-wrapper">
      <ChartContextLabel label={label} />
      <div
        ref={containerRef}
        className="chart-container"
        style={{ height }}
      />
      {chartReady && chartRef.current && children?.(chartRef.current)}
    </div>
  );
}

function ChartContextLabel({ label }: { label?: string }) {
  if (!label) return null;

  return (
    <div className="chart-context" aria-label={`Chart context: ${label}`}>
      <span>Chart context</span>
      <strong>{label}</strong>
    </div>
  );
}

export type { Time, IChartApi };
