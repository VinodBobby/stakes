"use client";

import { useEffect } from "react";
import {
  BaseChart,
  type BaseChartProps,
  type IChartApi,
  type Time,
} from "./BaseChart";
import {
  LineSeries,
  type LineSeriesPartialOptions,
  type LineData,
} from "lightweight-charts";
import { getThemeForeground } from "./theme";

export interface LineChartProps {
  data: LineData<Time>[];
  height?: number;
  loading?: boolean;
  error?: string;
  emptyMessage?: string;
  color?: string;
  lineWidth?: 1 | 2 | 3 | 4;
  showArea?: boolean;
  markers?: Array<{
    time: Time;
    position: "aboveBar" | "belowBar" | "inBar";
    color: string;
    shape: "circle" | "square" | "arrowUp" | "arrowDown";
    text?: string;
  }>;
  seriesOptions?: LineSeriesPartialOptions;
  chartOptions?: BaseChartProps["options"];
}

const defaultLineOptions: LineSeriesPartialOptions = {
  lineWidth: 2,
  crosshairMarkerVisible: true,
  lastValueVisible: true,
  priceLineVisible: false,
};

export function LineChart({
  data,
  height = 200,
  loading,
  error,
  emptyMessage,
  color,
  lineWidth = 2,
  markers,
  seriesOptions,
  chartOptions,
}: LineChartProps) {
  const empty = !loading && !error && data.length === 0;

  return (
    <BaseChart
      height={height}
      loading={loading}
      error={error}
      empty={empty}
      emptyMessage={emptyMessage}
      options={chartOptions}
    >
      {(chart) => (
        <LineChartSeries
          chart={chart}
          data={data}
          color={color}
          lineWidth={lineWidth}
          markers={markers}
          seriesOptions={seriesOptions}
        />
      )}
    </BaseChart>
  );
}

function LineChartSeries({
  chart,
  data,
  color,
  lineWidth,
  markers,
  seriesOptions,
}: {
  chart: IChartApi;
  data: LineData<Time>[];
  color?: string;
  lineWidth: 1 | 2 | 3 | 4;
  markers?: LineChartProps["markers"];
  seriesOptions?: LineSeriesPartialOptions;
}) {
  useEffect(() => {
    const resolvedColor = color ?? getThemeForeground();
    const series = chart.addSeries(LineSeries, {
      ...defaultLineOptions,
      color: resolvedColor,
      lineWidth,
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
  }, [chart, data, color, lineWidth, markers, seriesOptions]);

  return null;
}
