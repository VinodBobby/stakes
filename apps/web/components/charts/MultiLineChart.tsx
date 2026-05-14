"use client";

import { useEffect } from "react";
import { BaseChart, type IChartApi, type Time } from "./BaseChart";
import { LineSeries, type LineData, type LineSeriesPartialOptions } from "lightweight-charts";

export interface MultiLineChartProps {
  series: Array<{
    name: string;
    data: LineData<Time>[];
    color: string;
    lineWidth?: 1 | 2 | 3 | 4;
  }>;
  height?: number;
  loading?: boolean;
  error?: string;
  emptyMessage?: string;
  showLegend?: boolean;
}

export function MultiLineChart({
  series,
  height = 250,
  loading,
  error,
  emptyMessage,
  showLegend = true,
}: MultiLineChartProps) {
  const empty =
    !loading && !error && series.every((s) => s.data.length === 0);

  return (
    <div className="multi-line-chart">
      {showLegend && series.length > 0 && (
        <div className="chart-legend">
          {series.map((s) => (
            <div key={s.name} className="chart-legend-item">
              <span
                className="chart-legend-dot"
                style={{ backgroundColor: s.color }}
              />
              <span className="chart-legend-label">{s.name}</span>
            </div>
          ))}
        </div>
      )}
      <BaseChart
        height={height}
        loading={loading}
        error={error}
        empty={empty}
        emptyMessage={emptyMessage}
      >
        {(chart) => (
          <MultiLineChartSeries chart={chart} series={series} />
        )}
      </BaseChart>
    </div>
  );
}

function MultiLineChartSeries({
  chart,
  series,
}: {
  chart: IChartApi;
  series: MultiLineChartProps["series"];
}) {
  useEffect(() => {
    const seriesInstances = series.map((s) => {
      const options: LineSeriesPartialOptions = {
        color: s.color,
        lineWidth: s.lineWidth ?? 2,
        crosshairMarkerVisible: true,
        lastValueVisible: true,
        priceLineVisible: false,
      };

      const lineSeries = chart.addSeries(LineSeries, options);
      lineSeries.setData(s.data);
      return lineSeries;
    });

    chart.timeScale().fitContent();

    return () => {
      seriesInstances.forEach((instance) => {
        chart.removeSeries(instance);
      });
    };
  }, [chart, series]);

  return null;
}
