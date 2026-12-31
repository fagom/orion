/** Indicators KLineChart doesn't ship that Indian intraday traders lean on: session VWAP, Supertrend, ATR, and
 *  floor pivots with the central pivot range (CPR) and the previous period's high and low. */
import { type KLineData, registerIndicator } from "klinecharts";

import { DOWN, UP } from "./theme";

/** The built-in volume bars: part of the chart, so not in the indicator list. */
export const VOLUME = "ORION_VOLUME";
const VOLUME_HEIGHT = 0.2;

const IST_MS = 5.5 * 3600_000;
const DAY_MS = 86_400_000;
/** IST calendar day number of a bar. */
const istDay = (ts: number) => Math.floor((ts + IST_MS) / DAY_MS);

/** Wilder's average true range. */
function atr(data: KLineData[], n: number): (number | undefined)[] {
  const out: (number | undefined)[] = [];
  let prev: number | undefined;
  let sum = 0;
  data.forEach((k, i) => {
    const pc = i > 0 ? data[i - 1]!.close : k.close;
    const tr = Math.max(k.high - k.low, Math.abs(k.high - pc), Math.abs(k.low - pc));
    if (i < n) {
      sum += tr;
      if (i === n - 1) prev = sum / n;
    } else if (prev !== undefined) {
      prev = (prev * (n - 1) + tr) / n;
    }
    out.push(i >= n - 1 ? prev : undefined);
  });
  return out;
}

type Volume = { volume?: number; up?: boolean };
type Vwap = { vwap?: number };
type Super = { up?: number; dn?: number };
type Atr = { atr?: number };
type Pivots = Partial<Record<(typeof PIVOT_KEYS)[number], number>>;

const PIVOT_KEYS = ["r3", "r2", "r1", "tc", "p", "bc", "s1", "s2", "s3", "ph", "pl"] as const;
const PIVOT_TITLES: Record<(typeof PIVOT_KEYS)[number], string> = {
  r3: "R3", r2: "R2", r1: "R1", tc: "TC", p: "P", bc: "BC", s1: "S1", s2: "S2", s3: "S3", ph: "PH", pl: "PL",
};
const PIVOT_COLORS: Record<(typeof PIVOT_KEYS)[number], string> = {
  r3: "#ef4444", r2: "#f87171", r1: "#fca5a5", tc: "#a78bfa", p: "#8b5cf6", bc: "#a78bfa",
  s1: "#86efac", s2: "#4ade80", s3: "#22c55e", ph: "#94a3b8", pl: "#94a3b8",
};

/** The pivot period for a bar spacing: intraday bars use the previous day, daily the previous week, weekly the
 *  previous month, monthly the previous year. */
function periodKey(spacing: number): (ts: number) => number {
  if (spacing < DAY_MS * 0.9) return istDay;
  if (spacing < DAY_MS * 6) return (ts) => Math.floor((istDay(ts) + 3) / 7); // weeks starting Monday
  const d = (ts: number) => new Date(ts + IST_MS);
  if (spacing < DAY_MS * 25) return (ts) => d(ts).getUTCFullYear() * 12 + d(ts).getUTCMonth();
  return (ts) => d(ts).getUTCFullYear();
}

let registered = false;

export function registerOrionIndicators() {
  if (registered) return;
  registered = true;

  registerIndicator<Vwap>({
    name: "VWAP",
    shortName: "VWAP",
    series: "price",
    precision: 2,
    figures: [{ key: "vwap", title: "VWAP: ", type: "line" }],
    styles: { lines: [{ color: "#f59e0b", size: 1.5 }] },
    calc: (data) => {
      let day = -1;
      let pv = 0;
      let vol = 0;
      return data.map((k) => {
        const d = istDay(k.timestamp);
        if (d !== day) {
          day = d;
          pv = 0;
          vol = 0;
        }
        const v = k.volume ?? 0;
        pv += ((k.high + k.low + k.close) / 3) * v;
        vol += v;
        return { vwap: vol > 0 ? pv / vol : undefined };
      });
    },
  });

  registerIndicator<Super, number>({
    name: "SUPERTREND",
    shortName: "ST",
    series: "price",
    precision: 2,
    calcParams: [10, 3],
    figures: [
      { key: "up", title: "Up: ", type: "line" },
      { key: "dn", title: "Down: ", type: "line" },
    ],
    styles: { lines: [{ color: "#22c55e", size: 1.5 }, { color: "#ef4444", size: 1.5 }] },
    calc: (data, ind) => {
      const n = ind.calcParams[0] ?? 10;
      const mult = ind.calcParams[1] ?? 3;
      const a = atr(data, n);
      let upper = 0;
      let lower = 0;
      let trend = 1;
      return data.map((k, i) => {
        const r = a[i];
        if (r === undefined) return {};
        const mid = (k.high + k.low) / 2;
        const bu = mid + mult * r;
        const bl = mid - mult * r;
        const pc = i > 0 ? data[i - 1]!.close : k.close;
        const first = a[i - 1] === undefined;
        upper = first || bu < upper || pc > upper ? bu : upper;
        lower = first || bl > lower || pc < lower ? bl : lower;
        if (!first) {
          if (trend === 1 && k.close < lower) trend = -1;
          else if (trend === -1 && k.close > upper) trend = 1;
        }
        return trend === 1 ? { up: lower } : { dn: upper };
      });
    },
  });

  registerIndicator<Atr, number>({
    name: "ATR",
    shortName: "ATR",
    precision: 2,
    calcParams: [14],
    figures: [{ key: "atr", title: "ATR: ", type: "line" }],
    calc: (data, ind) => atr(data, ind.calcParams[0] ?? 14).map((v) => ({ atr: v })),
  });

  // Volume sits along the bottom of the candles, as on TradingView. It draws itself against the tallest bar on
  // screen: as a declared figure its values would stretch the price axis.
  registerIndicator<Volume>({
    name: VOLUME,
    shortName: "Vol",
    precision: 0,
    zLevel: -1,
    figures: [],
    calc: (data) => data.map((k) => ({ volume: k.volume, up: k.close >= k.open })),
    // The candle readout above already shows the volume.
    createTooltipDataSource: () => ({ name: "", calcParamsText: "", features: [], legends: [] }),
    draw: ({ ctx, chart, indicator, bounding, xAxis }) => {
      const { from, to } = chart.getVisibleRange();
      const rows = indicator.result;
      let max = 0;
      for (let i = from; i < to; i++) max = Math.max(max, rows[i]?.volume ?? 0);
      if (!max) return true;
      const { halfGapBar } = chart.getBarSpace();
      const width = Math.max(1, halfGapBar * 2);
      ctx.save();
      for (let i = from; i < to; i++) {
        const row = rows[i];
        if (!row?.volume) continue;
        const h = Math.max(1, (row.volume / max) * bounding.height * VOLUME_HEIGHT);
        ctx.fillStyle = `${row.up ? UP : DOWN}4d`;
        ctx.fillRect(xAxis.convertToPixel(i) - width / 2, bounding.height - h, width, h);
      }
      ctx.restore();
      return true;
    },
  });

  // Pivots draw themselves instead of declaring figures: KLineChart fits the price axis to every figure value,
  // and R3/S3 sit far from price, which would squash the candles into a thin band. Drawn this way the axis
  // follows price and far levels just sit off-screen, as on TradingView.
  registerIndicator<Pivots>({
    name: "PIVOTS",
    shortName: "CPR",
    series: "price",
    precision: 2,
    figures: [],
    createTooltipDataSource: ({ indicator, crosshair }) => {
      const row = indicator.result[crosshair.dataIndex ?? indicator.result.length - 1] ?? {};
      return {
        name: "CPR",
        calcParamsText: "",
        features: [],
        legends: PIVOT_KEYS.filter((k) => row[k] !== undefined).map((k) => ({
          title: { text: `${PIVOT_TITLES[k]}: `, color: PIVOT_COLORS[k] },
          value: { text: row[k]!.toFixed(2), color: PIVOT_COLORS[k] },
        })),
      };
    },
    draw: ({ ctx, chart, indicator, bounding, xAxis, yAxis }) => {
      const { from, to } = chart.getVisibleRange();
      const half = chart.getBarSpace().halfGapBar;
      const rows = indicator.result;
      ctx.save();
      ctx.lineWidth = 1;
      ctx.font = "10px sans-serif";
      ctx.textBaseline = "bottom";
      for (const key of PIVOT_KEYS) {
        ctx.strokeStyle = PIVOT_COLORS[key];
        ctx.fillStyle = PIVOT_COLORS[key];
        ctx.setLineDash(key === "ph" || key === "pl" ? [4, 3] : []);
        let i = from;
        while (i < to) {
          const v = rows[i]?.[key];
          if (v === undefined) {
            i++;
            continue;
          }
          let j = i; // run of bars sharing this level (one pivot period)
          while (j + 1 < to && rows[j + 1]?.[key] === v) j++;
          const y = yAxis.convertToPixel(v);
          if (y >= 0 && y <= bounding.height) {
            const x0 = xAxis.convertToPixel(i) - half;
            const x1 = xAxis.convertToPixel(j) + half;
            ctx.beginPath();
            ctx.moveTo(x0, y);
            ctx.lineTo(x1, y);
            ctx.stroke();
            if (x1 - x0 > 40) {
              ctx.textAlign = "right";
              ctx.fillText(PIVOT_TITLES[key], x1 - 2, y - 1);
            }
          }
          i = j + 1;
        }
      }
      ctx.restore();
      return true;
    },
    calc: (data) => {
      if (data.length < 2) return data.map(() => ({}));
      const spacing = Math.min(...data.slice(1, 50).map((k, i) => k.timestamp - data[i]!.timestamp));
      const key = periodKey(spacing);
      // High, low and close of each period, in order.
      const periods = new Map<number, { h: number; l: number; c: number }>();
      for (const k of data) {
        const p = key(k.timestamp);
        const cur = periods.get(p);
        if (cur) {
          cur.h = Math.max(cur.h, k.high);
          cur.l = Math.min(cur.l, k.low);
          cur.c = k.close;
        } else periods.set(p, { h: k.high, l: k.low, c: k.close });
      }
      const order = [...periods.keys()];
      const prevOf = new Map(order.map((p, i) => [p, i > 0 ? periods.get(order[i - 1]!) : undefined]));
      return data.map((k) => {
        const prev = prevOf.get(key(k.timestamp));
        if (!prev) return {};
        const { h, l, c } = prev;
        const p = (h + l + c) / 3;
        const bc = (h + l) / 2;
        const tc = 2 * p - bc;
        return {
          p,
          tc: Math.max(tc, bc),
          bc: Math.min(tc, bc),
          r1: 2 * p - l,
          s1: 2 * p - h,
          r2: p + (h - l),
          s2: p - (h - l),
          r3: h + 2 * (p - l),
          s3: l - 2 * (h - p),
          ph: h,
          pl: l,
        };
      });
    },
  });
}

/** Heikin-Ashi candles from regular ones. */
export function heikinAshi(bars: KLineData[]): KLineData[] {
  const out: KLineData[] = [];
  bars.forEach((k, i) => {
    const close = (k.open + k.high + k.low + k.close) / 4;
    const open = i === 0 ? (k.open + k.close) / 2 : (out[i - 1]!.open + out[i - 1]!.close) / 2;
    out.push({ ...k, open, close, high: Math.max(k.high, open, close), low: Math.min(k.low, open, close) });
  });
  return out;
}
