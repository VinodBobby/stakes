"use client";

import { useEffect } from "react";
import { BaseChart, type IChartApi, type Time } from "./BaseChart";
import {
  createSeriesMarkers,
  LineSeries,
  type LineData,
  type LineSeriesPartialOptions,
  type SeriesMarker,
} from "lightweight-charts";

export interface MultiLineChartProps {
  series: Array<{
    name: string;
    data: LineData<Time>[];
    color: string;
    lineWidth?: 1 | 2 | 3 | 4;
    showPoints?: boolean;
  }>;
  height?: number;
  loading?: boolean;
  error?: string;
  emptyMessage?: string;
  showLegend?: boolean;
  contextLabel?: string;
  markers?: SeriesMarker<Time>[];
}

export function MultiLineChart({
  series,
  height = 250,
  loading,
  error,
  emptyMessage,
  showLegend = true,
  contextLabel,
  markers,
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
        label={contextLabel}
        loading={loading}
        error={error}
        empty={empty}
        emptyMessage={emptyMessage}
      >
        {(chart) => (
          <MultiLineChartSeries chart={chart} series={series} markers={markers} />
        )}
      </BaseChart>
    </div>
  );
}

function MultiLineChartSeries({
  chart,
  series,
  markers,
}: {
  chart: IChartApi;
  series: MultiLineChartProps["series"];
  markers?: MultiLineChartProps["markers"];
}) {
  useEffect(() => {
    const seriesInstances = series.map((s) => {
      const options: LineSeriesPartialOptions = {
        color: s.color,
        lineWidth: s.lineWidth ?? 2,
        crosshairMarkerVisible: true,
        lastValueVisible: true,
        priceLineVisible: false,
        pointMarkersVisible: s.showPoints ?? false,
        ...(s.showPoints ? { pointMarkersRadius: 3 } : {}),
      };

      const lineSeries = chart.addSeries(LineSeries, options);
      lineSeries.setData(s.data);
      return lineSeries;
    });
    const markerPlugin =
      seriesInstances[0] && markers?.length
        ? createSeriesMarkers(seriesInstances[0], markers)
        : null;

    chart.timeScale().fitContent();

    return () => {
      try {
        markerPlugin?.detach();
      } catch {
        // The chart may already be disposed during fast route changes.
      }
      seriesInstances.forEach((instance) => {
        try {
          chart.removeSeries(instance);
        } catch {
          // The chart may already be disposed during fast route changes.
        }
      });
    };
  }, [chart, series, markers]);

  return null;
}
