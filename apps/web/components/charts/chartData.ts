"use client";

import type { Time } from "lightweight-charts";

// Generate mock time series data for charts
export function generateLineChartData(
  days: number = 90,
  startValue: number = 100,
  volatility: number = 0.02,
): Array<{ time: Time; value: number }> {
  const data: Array<{ time: Time; value: number }> = [];
  let value = startValue;
  const startDate = new Date();
  startDate.setDate(startDate.getDate() - days);

  for (let i = 0; i < days; i++) {
    const date = new Date(startDate);
    date.setDate(date.getDate() + i);
    const change = (Math.random() - 0.5) * 2 * volatility * value;
    value = Math.max(value + change, 1);
    data.push({
      time: date.toISOString().split("T")[0] as Time,
      value: Math.round(value * 100) / 100,
    });
  }

  return data;
}

export function generateAreaChartData(
  days: number = 90,
  startValue: number = 10000,
  trend: number = 0.001,
  volatility: number = 0.015,
): Array<{ time: Time; value: number }> {
  const data: Array<{ time: Time; value: number }> = [];
  let value = startValue;
  const startDate = new Date();
  startDate.setDate(startDate.getDate() - days);

  for (let i = 0; i < days; i++) {
    const date = new Date(startDate);
    date.setDate(date.getDate() + i);
    const trendComponent = trend * value;
    const randomComponent = (Math.random() - 0.5) * 2 * volatility * value;
    value = Math.max(value + trendComponent + randomComponent, 1);
    data.push({
      time: date.toISOString().split("T")[0] as Time,
      value: Math.round(value * 100) / 100,
    });
  }

  return data;
}

export function generateCandlestickData(
  days: number = 90,
  startPrice: number = 150,
  volatility: number = 0.02,
): Array<{
  time: Time;
  open: number;
  high: number;
  low: number;
  close: number;
}> {
  const data: Array<{
    time: Time;
    open: number;
    high: number;
    low: number;
    close: number;
  }> = [];
  let close = startPrice;
  const startDate = new Date();
  startDate.setDate(startDate.getDate() - days);

  for (let i = 0; i < days; i++) {
    const date = new Date(startDate);
    date.setDate(date.getDate() + i);
    const open = close;
    const change = (Math.random() - 0.5) * 2 * volatility * open;
    close = Math.max(open + change, 1);
    const high = Math.max(open, close) * (1 + Math.random() * 0.01);
    const low = Math.min(open, close) * (1 - Math.random() * 0.01);

    data.push({
      time: date.toISOString().split("T")[0] as Time,
      open: Math.round(open * 100) / 100,
      high: Math.round(high * 100) / 100,
      low: Math.round(low * 100) / 100,
      close: Math.round(close * 100) / 100,
    });
  }

  return data;
}

export function generateHistogramData(
  days: number = 90,
  baseValue: number = 0,
  range: number = 5,
): Array<{ time: Time; value: number; color?: string }> {
  const data: Array<{ time: Time; value: number; color?: string }> = [];
  const startDate = new Date();
  startDate.setDate(startDate.getDate() - days);

  for (let i = 0; i < days; i++) {
    const date = new Date(startDate);
    date.setDate(date.getDate() + i);
    const value = baseValue + (Math.random() - 0.5) * range;
    data.push({
      time: date.toISOString().split("T")[0] as Time,
      value: Math.round(value * 100) / 100,
      color: value >= 0 ? "#0b6035" : "#e40014",
    });
  }

  return data;
}

export function generateConfidenceHistory(
  days: number = 60,
  baseScore: number = 55,
  volatility: number = 5,
): Array<{ time: Time; value: number }> {
  const data: Array<{ time: Time; value: number }> = [];
  let score = baseScore;
  const startDate = new Date();
  startDate.setDate(startDate.getDate() - days);

  for (let i = 0; i < days; i++) {
    const date = new Date(startDate);
    date.setDate(date.getDate() + i);
    const change = (Math.random() - 0.5) * volatility;
    score = Math.min(Math.max(score + change, 0), 100);
    data.push({
      time: date.toISOString().split("T")[0] as Time,
      value: Math.round(score),
    });
  }

  return data;
}

export function generateDrawdownData(
  equityCurve: Array<{ time: Time; value: number }>,
): Array<{ time: Time; value: number; color?: string }> {
  let peak = equityCurve[0]?.value ?? 0;
  return equityCurve.map((point) => {
    if (point.value > peak) peak = point.value;
    const drawdown = ((point.value - peak) / peak) * 100;
    return {
      time: point.time,
      value: Math.round(drawdown * 100) / 100,
      color: "#e40014",
    };
  });
}
