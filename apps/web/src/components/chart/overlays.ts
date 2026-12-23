/** Chart overlays for Orion's own book: trade markers (entry, exit and the path between) and level lines
 *  (entry, stop, target of open positions). Locked, so they can't be dragged like a drawing. */
import { type OverlayFigure, registerOverlay } from "klinecharts";

export type TradeMark = {
  side: "BUY" | "SELL";
  label: string;
  exitLabel?: string;
  win?: boolean;
  open: boolean;
};

export type LevelMark = { label: string; color: string; dashed?: boolean };

const GREEN = "#22c55e";
const RED = "#ef4444";
const MUTED = "#94a3b8";

const tag = (color: string) => ({
  style: "fill" as const,
  color: "#ffffff",
  size: 11,
  weight: 500,
  backgroundColor: color,
  borderRadius: 3,
  paddingLeft: 4,
  paddingRight: 4,
  paddingTop: 2,
  paddingBottom: 2,
  borderSize: 0,
  borderColor: color,
});

let registered = false;

export function registerOrionOverlays() {
  if (registered) return;
  registered = true;

  registerOverlay<TradeMark>({
    name: "orionTrade",
    totalStep: 3,
    lock: true,
    needDefaultPointFigure: false,
    needDefaultXAxisFigure: false,
    needDefaultYAxisFigure: false,
    createPointFigures: ({ coordinates, overlay }) => {
      const m = overlay.extendData;
      if (!m || coordinates.length === 0) return [];
      const figs: OverlayFigure[] = [];
      const color = m.side === "BUY" ? GREEN : RED;
      const e = coordinates[0]!;
      const x = coordinates[1];
      if (x) {
        figs.push({
          type: "line",
          attrs: { coordinates: [e, x] },
          styles: { style: "dashed", dashedValue: [4, 3], color: m.win ? GREEN : m.win === false ? RED : MUTED, size: 1 },
          ignoreEvent: true,
        });
      }
      // Entry: an arrow under the bar for a buy, over it for a sell.
      const dir = m.side === "BUY" ? 1 : -1;
      const tipY = e.y + dir * 4;
      const baseY = tipY + dir * 9;
      figs.push({
        type: "polygon",
        attrs: { coordinates: [{ x: e.x, y: tipY }, { x: e.x - 6, y: baseY }, { x: e.x + 6, y: baseY }] },
        styles: { style: "fill", color },
        ignoreEvent: true,
      });
      figs.push({
        type: "text",
        attrs: { x: e.x, y: baseY + dir * 3, text: m.label, align: "center", baseline: dir === 1 ? "top" : "bottom" },
        styles: tag(color),
        ignoreEvent: true,
      });
      if (x) {
        const xc = m.win ? GREEN : m.win === false ? RED : MUTED;
        figs.push({ type: "circle", attrs: { x: x.x, y: x.y, r: 4 }, styles: { style: "stroke_fill", color: "#ffffff", borderColor: xc, borderSize: 2 }, ignoreEvent: true });
        if (m.exitLabel) {
          figs.push({
            type: "text",
            attrs: { x: x.x + 8, y: x.y, text: m.exitLabel, align: "left", baseline: "middle" },
            styles: tag(xc),
            ignoreEvent: true,
          });
        }
      }
      return figs;
    },
  });

  registerOverlay({
    name: "rectangle",
    totalStep: 3,
    needDefaultPointFigure: true,
    needDefaultXAxisFigure: true,
    needDefaultYAxisFigure: true,
    createPointFigures: ({ coordinates }) => {
      const a = coordinates[0];
      const b = coordinates[1];
      if (!a || !b) return [];
      return [{
        type: "rect",
        attrs: { x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), width: Math.abs(b.x - a.x), height: Math.abs(b.y - a.y) },
        styles: { style: "stroke_fill" },
      }];
    },
  });

  // Price and time range: change, percent and bar count between two points.
  registerOverlay({
    name: "measure",
    totalStep: 3,
    needDefaultPointFigure: true,
    needDefaultXAxisFigure: true,
    needDefaultYAxisFigure: true,
    createPointFigures: ({ coordinates, overlay, chart }) => {
      const a = coordinates[0];
      const b = coordinates[1];
      if (!a || !b) return [];
      const [pa, pb] = overlay.points;
      const v0 = pa?.value ?? 0;
      const v1 = pb?.value ?? 0;
      const diff = v1 - v0;
      const pct = v0 ? (diff / v0) * 100 : 0;
      // Saved drawings come back with timestamps only, so count bars from the data rather than dataIndex.
      const ts = [pa?.timestamp, pb?.timestamp].sort((x, y) => (x ?? 0) - (y ?? 0));
      const bars =
        ts[0] !== undefined && ts[1] !== undefined
          ? chart.getDataList().filter((k) => k.timestamp > ts[0]! && k.timestamp <= ts[1]!).length
          : Math.abs((pb?.dataIndex ?? 0) - (pa?.dataIndex ?? 0));
      const color = diff >= 0 ? GREEN : RED;
      const text = `${diff >= 0 ? "+" : ""}${diff.toFixed(2)} (${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%) · ${bars} bars`;
      const top = Math.min(a.y, b.y);
      const bottom = Math.max(a.y, b.y);
      return [
        {
          type: "rect",
          attrs: { x: Math.min(a.x, b.x), y: top, width: Math.abs(b.x - a.x), height: bottom - top },
          styles: { style: "fill", color: diff >= 0 ? "rgba(34,197,94,0.14)" : "rgba(239,68,68,0.14)" },
        },
        {
          type: "line",
          attrs: { coordinates: [{ x: (a.x + b.x) / 2, y: a.y }, { x: (a.x + b.x) / 2, y: b.y }] },
          styles: { color, size: 1 },
        },
        {
          type: "text",
          attrs: { x: (a.x + b.x) / 2, y: diff >= 0 ? top - 4 : bottom + 4, text, align: "center", baseline: diff >= 0 ? "bottom" : "top" },
          styles: tag(color),
        },
      ];
    },
  });

  registerOverlay<LevelMark>({
    name: "orionLevel",
    totalStep: 2,
    lock: true,
    needDefaultPointFigure: false,
    needDefaultXAxisFigure: false,
    needDefaultYAxisFigure: false,
    createPointFigures: ({ coordinates, bounding, overlay }) => {
      const m = overlay.extendData;
      if (!m || !coordinates[0]) return [];
      const y = coordinates[0].y;
      return [
        {
          type: "line",
          attrs: { coordinates: [{ x: 0, y }, { x: bounding.width, y }] },
          styles: { style: m.dashed ? "dashed" : "solid", dashedValue: [6, 4], color: m.color, size: 1 },
          ignoreEvent: true,
        },
        {
          type: "text",
          attrs: { x: bounding.width - 6, y, text: m.label, align: "right", baseline: "middle" },
          styles: tag(m.color),
          ignoreEvent: true,
        },
      ];
    },
  });
}
