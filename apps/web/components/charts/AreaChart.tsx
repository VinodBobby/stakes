"use client";

import { useEffect } from "react";
import { BaseChart, type IChartApi, type Time } from "./BaseChart";
import { AreaSeries, type AreaSeriesPartialOptions, type AreaData } from "lightweight-charts";

export interface AreaChartProps {
  data: AreaData<Time>[];
  height?: number;
  loading?: boolean;
  error?: string;
  emptyMessage?: string;
  lineColor?: string;
  topColor?: string;
  bottomColor?: string;
  markers?: Array<{
    time: Time;
    position: "aboveBar" | "belowBar" | "inBar";
    color: string;
    shape: "circle" | "square" | "arrowUp" | "arrowDown";
    text?: string;
  }>;
  seriesOptions?: AreaSeriesPartialOptions;
}

export function AreaChart({
  data,
  height = 200,
  loading,
  error,
  emptyMessage,
  lineColor = "#50bb04",
  topColor,
  bottomColor,
  markers,
  seriesOptions,
}: AreaChartProps) {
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
        <AreaChartSeries
          chart={chart}
          data={data}
          lineColor={lineColor}
          topColor={topColor ?? `${lineColor}40`}
          bottomColor={bottomColor ?? `${lineColor}05`}
          markers={markers}
          seriesOptions={seriesOptions}
        />
      )}
    </BaseChart>
  );
}

function AreaChartSeries({
  chart,
  data,
  lineColor,
  topColor,
  bottomColor,
  markers,
  seriesOptions,
}: {
  chart: IChartApi;
  data: AreaData<Time>[];
  lineColor: string;
  topColor: string;
  bottomColor: string;
  markers?: AreaChartProps["markers"];
  seriesOptions?: AreaSeriesPartialOptions;
}) {
  useEffect(() => {
    const series = chart.addSeries(AreaSeries, {
      lineColor,
      topColor,
      bottomColor,
      lineWidth: 2,
      crosshairMarkerVisible: true,
      lastValueVisible: true,
      priceLineVisible: false,
      ...seriesOptions,
    });

    series.setData(data);
    chart.timeScale().fitContent();

    return () => {
      try {
        chart.removeSeries(series);
      } catch {
        // The chart may already be disposed during fast route/screen changes.
      }
    };
  }, [chart, data, lineColor, topColor, bottomColor, markers, seriesOptions]);

  return null;
}
