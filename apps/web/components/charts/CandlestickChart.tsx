"use client";

import { useEffect } from "react";
import { BaseChart, type IChartApi, type Time } from "./BaseChart";
import { CandlestickSeries, type CandlestickSeriesPartialOptions, type CandlestickData } from "lightweight-charts";
import { getThemeForeground } from "./theme";

export interface CandlestickChartProps {
  data: CandlestickData<Time>[];
  height?: number;
  loading?: boolean;
  error?: string;
  emptyMessage?: string;
  contextLabel?: string;
  upColor?: string;
  downColor?: string;
  markers?: Array<{
    time: Time;
    position: "aboveBar" | "belowBar" | "inBar";
    color: string;
    shape: "circle" | "square" | "arrowUp" | "arrowDown";
    text?: string;
  }>;
  seriesOptions?: CandlestickSeriesPartialOptions;
}

const defaultCandlestickOptions: CandlestickSeriesPartialOptions = {
  downColor: "#e40014",
  borderDownColor: "#e40014",
  wickDownColor: "#e40014",
};

export function CandlestickChart({
  data,
  height = 300,
  loading,
  error,
  emptyMessage,
  contextLabel,
  upColor,
  downColor = "#e40014",
  markers,
  seriesOptions,
}: CandlestickChartProps) {
  const empty = !loading && !error && data.length === 0;

  return (
    <BaseChart
      height={height}
      label={contextLabel}
      loading={loading}
      error={error}
      empty={empty}
      emptyMessage={emptyMessage}
    >
      {(chart) => (
        <CandlestickChartSeries
          chart={chart}
          data={data}
          upColor={upColor}
          downColor={downColor}
          markers={markers}
          seriesOptions={seriesOptions}
        />
      )}
    </BaseChart>
  );
}

function CandlestickChartSeries({
  chart,
  data,
  upColor,
  downColor,
  markers,
  seriesOptions,
}: {
  chart: IChartApi;
  data: CandlestickData<Time>[];
  upColor?: string;
  downColor: string;
  markers?: CandlestickChartProps["markers"];
  seriesOptions?: CandlestickSeriesPartialOptions;
}) {
  useEffect(() => {
    const resolvedUpColor = upColor ?? getThemeForeground();
    const series = chart.addSeries(CandlestickSeries, {
      ...defaultCandlestickOptions,
      upColor: resolvedUpColor,
      downColor,
      borderUpColor: resolvedUpColor,
      borderDownColor: downColor,
      wickUpColor: resolvedUpColor,
      wickDownColor: downColor,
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
  }, [chart, data, upColor, downColor, markers, seriesOptions]);

  return null;
}
