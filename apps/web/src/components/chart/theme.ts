import type { CandleType, DeepPartial, Styles } from "klinecharts";

export const UP = "#22ab94";
export const DOWN = "#f23645";

/** Chart styles for the app's light or dark theme. The canvas is transparent so the page background shows.
 *  On phones the readouts would cover the candles, so they only show with the crosshair (press and hold). */
export function chartStyles(dark: boolean, type: CandleType, phone = false): DeepPartial<Styles> {
  const text = dark ? "#9ca3af" : "#6b7280";
  const grid = dark ? "rgba(148,163,184,0.08)" : "rgba(15,23,42,0.06)";
  const axis = dark ? "rgba(148,163,184,0.18)" : "rgba(15,23,42,0.12)";
  const cross = dark ? "#64748b" : "#94a3b8";
  const label = dark ? "#1e293b" : "#334155";
  const tooltipText = dark ? "#cbd5e1" : "#334155";
  return {
    grid: {
      horizontal: { color: grid, style: "solid" },
      vertical: { color: grid, style: "solid" },
    },
    candle: {
      type,
      bar: {
        upColor: UP,
        downColor: DOWN,
        noChangeColor: text,
        upBorderColor: UP,
        downBorderColor: DOWN,
        noChangeBorderColor: text,
        upWickColor: UP,
        downWickColor: DOWN,
        noChangeWickColor: text,
      },
      area: {
        lineColor: "#3b82f6",
        backgroundColor: [
          { offset: 0, color: "rgba(59,130,246,0.02)" },
          { offset: 1, color: "rgba(59,130,246,0.25)" },
        ],
      },
      priceMark: {
        high: { color: text },
        low: { color: text },
        last: {
          upColor: UP,
          downColor: DOWN,
          noChangeColor: text,
          line: { style: "dashed", dashedValue: [3, 3] },
        },
      },
      tooltip: {
        showRule: phone ? "follow_cross" : "always",
        title: { color: tooltipText },
        legend: { color: tooltipText },
      },
    },
    indicator: {
      tooltip: { showRule: phone ? "follow_cross" : "always", title: { color: tooltipText }, legend: { color: tooltipText } },
      lines: [
        { color: "#f59e0b" },
        { color: "#3b82f6" },
        { color: "#a855f7" },
        { color: "#ec4899" },
        { color: "#14b8a6" },
      ],
      bars: [{ upColor: `${UP}99`, downColor: `${DOWN}99`, noChangeColor: `${text}99` }],
    },
    xAxis: {
      axisLine: { color: axis },
      tickLine: { color: axis },
      tickText: { color: text, size: phone ? 10 : 12 },
    },
    yAxis: {
      axisLine: { color: axis },
      tickLine: { color: axis },
      tickText: { color: text, size: phone ? 10 : 12 },
    },
    separator: { color: axis },
    crosshair: {
      horizontal: {
        line: { color: cross },
        text: { backgroundColor: label, borderColor: label },
      },
      vertical: {
        line: { color: cross },
        text: { backgroundColor: label, borderColor: label },
      },
    },
    overlay: {
      line: { color: "#3b82f6" },
      point: { color: "#3b82f6", borderColor: "rgba(59,130,246,0.35)", activeColor: "#3b82f6" },
      polygon: { color: "rgba(59,130,246,0.12)", borderColor: "#3b82f6" },
      rect: { color: "rgba(59,130,246,0.12)", borderColor: "#3b82f6" },
      text: { color: dark ? "#e2e8f0" : "#0f172a" },
    },
  };
}
