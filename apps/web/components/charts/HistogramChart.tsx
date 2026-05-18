"use client";

import { useEffect } from "react";
import { BaseChart, type IChartApi, type Time } from "./BaseChart";
import { HistogramSeries, type HistogramSeriesPartialOptions, type HistogramData } from "lightweight-charts";
import { getThemeForeground } from "./theme";

export interface HistogramChartProps {
  data: HistogramData<Time>[];
  height?: number;
  loading?: boolean;
  error?: string;
  emptyMessage?: string;
  positiveColor?: string;
  negativeColor?: string;
  seriesOptions?: HistogramSeriesPartialOptions;
}

export function HistogramChart({
  data,
  height = 150,
  loading,
  error,
  emptyMessage,
  positiveColor,
  negativeColor = "#e40014",
  seriesOptions,
}: HistogramChartProps) {
  const empty = !loading && !error && data.length === 0;

  return (
    <BaseChart
      height={height}
      loading={loading}
      error={error}
      empty={empty}
      emptyMessage={emptyMessage}
    >
      {(chart) => (
        <HistogramChartSeries
          chart={chart}
          data={data}
          positiveColor={positiveColor}
          negativeColor={negativeColor}
          seriesOptions={seriesOptions}
        />
      )}
    </BaseChart>
  );
}

function HistogramChartSeries({
  chart,
  data,
  positiveColor,
  negativeColor,
  seriesOptions,
}: {
  chart: IChartApi;
  data: HistogramData<Time>[];
  positiveColor?: string;
  negativeColor: string;
  seriesOptions?: HistogramSeriesPartialOptions;
}) {
  useEffect(() => {
    const resolvedPositiveColor = positiveColor ?? getThemeForeground();
    const series = chart.addSeries(HistogramSeries, {
      priceFormat: { type: "percent" },
      ...seriesOptions,
    });

    const coloredData = data.map((d) => ({
      ...d,
      color: d.value >= 0 ? resolvedPositiveColor : negativeColor,
    }));

    series.setData(coloredData);
    chart.timeScale().fitContent();

    return () => {
      try {
        chart.removeSeries(series);
      } catch {
        // The chart may already be disposed during fast route/screen changes.
      }
    };
  }, [chart, data, positiveColor, negativeColor, seriesOptions]);

  return null;
}
