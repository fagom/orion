/** Charts: TradingView-style candles for everything the firm follows, with indicators, drawing tools, live
 *  updates and Orion's own paper trades (entries, exits, open stops and targets) drawn on the chart. */
import {
  type CandleType,
  type Chart,
  type DataLoader,
  dispose,
  init,
  type KLineData,
  type OverlayCreate,
  type Period,
} from "klinecharts";
import {
  Camera,
  ChartCandlestick,
  Check,
  ChevronDown,
  Eye,
  EyeOff,
  Lock,
  LockOpen,
  Magnet,
  Maximize,
  Minimize,
  Minus,
  MousePointer2,
  MoveHorizontal,
  MoveVertical,
  PenLine,
  Ruler,
  Search,
  Slash,
  SlidersHorizontal,
  Square,
  Trash2,
  TrendingUp,
  Type,
  X,
} from "lucide-react";
import { type ComponentType, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import {
  type ChartInstrument,
  type ChartTrade,
  fetchChartBars,
  fetchChartQuote,
  searchSymbols,
  useChartInstruments,
  useChartTrades,
} from "@/api/client";
import { BarCountdown } from "@/components/chart/BarCountdown";
import { heikinAshi, registerOrionIndicators, VOLUME } from "@/components/chart/indicators";
import { type LevelMark, registerOrionOverlays, type TradeMark } from "@/components/chart/overlays";
import { chartStyles, DOWN, UP } from "@/components/chart/theme";
import { PageHeader } from "@/components/layout/Layout";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { sessionOpen } from "@/lib/bars";
import { useAmountsHidden } from "@/lib/privacy";
import { usePhone } from "@/lib/usePhone";
import { cn } from "@/lib/utils";

registerOrionIndicators();
registerOrionOverlays();

// ------------------------------------------------------------------ setup --

type Interval = "1m" | "3m" | "5m" | "15m" | "30m" | "1h" | "4h" | "D" | "W" | "M";
const INTERVALS: { key: Interval; period: Period; ms: number }[] = [
  { key: "1m", period: { type: "minute", span: 1 }, ms: 60_000 },
  { key: "3m", period: { type: "minute", span: 3 }, ms: 180_000 },
  { key: "5m", period: { type: "minute", span: 5 }, ms: 300_000 },
  { key: "15m", period: { type: "minute", span: 15 }, ms: 900_000 },
  { key: "30m", period: { type: "minute", span: 30 }, ms: 1_800_000 },
  { key: "1h", period: { type: "hour", span: 1 }, ms: 3_600_000 },
  { key: "4h", period: { type: "hour", span: 4 }, ms: 14_400_000 },
  { key: "D", period: { type: "day", span: 1 }, ms: 86_400_000 },
  { key: "W", period: { type: "week", span: 1 }, ms: 7 * 86_400_000 },
  { key: "M", period: { type: "month", span: 1 }, ms: 30 * 86_400_000 },
];
const intervalOf = (p: Period): Interval =>
  INTERVALS.find((i) => i.period.type === p.type && i.period.span === p.span)?.key ?? "5m";

type ChartKind = CandleType | "heikin_ashi";
const CHART_KINDS: { key: ChartKind; label: string }[] = [
  { key: "candle_solid", label: "Candles" },
  { key: "candle_up_stroke", label: "Hollow candles" },
  { key: "heikin_ashi", label: "Heikin-Ashi" },
  { key: "ohlc", label: "Bars (OHLC)" },
  { key: "area", label: "Area" },
];

type IndicatorDef = { name: string; label: string; params?: number[] };
const MAIN_INDICATORS: IndicatorDef[] = [
  { name: "EMA", label: "Exponential moving averages", params: [9, 21, 50] },
  { name: "MA", label: "Simple moving averages", params: [20, 50, 200] },
  { name: "VWAP", label: "VWAP (session)" },
  { name: "SUPERTREND", label: "Supertrend", params: [10, 3] },
  { name: "BOLL", label: "Bollinger bands", params: [20, 2] },
  { name: "PIVOTS", label: "Pivots + CPR + previous high/low" },
  { name: "SAR", label: "Parabolic SAR", params: [2, 2, 20] },
  { name: "BBI", label: "Bull and bear index", params: [3, 6, 12, 24] },
];
const SUB_INDICATORS: IndicatorDef[] = [
  { name: "VOL", label: "Volume with average", params: [20] },
  { name: "RSI", label: "RSI", params: [14] },
  { name: "MACD", label: "MACD", params: [12, 26, 9] },
  { name: "ATR", label: "Average true range", params: [14] },
  { name: "DMI", label: "ADX / DMI", params: [14, 6] },
  { name: "KDJ", label: "Stochastic (KDJ)", params: [9, 3, 3] },
  { name: "CCI", label: "CCI", params: [20] },
  { name: "WR", label: "Williams %R", params: [14] },
  { name: "OBV", label: "On-balance volume", params: [30] },
  { name: "ROC", label: "Rate of change", params: [12, 6] },
  { name: "MTM", label: "Momentum", params: [12, 6] },
  { name: "TRIX", label: "TRIX", params: [12, 9] },
  { name: "AO", label: "Awesome oscillator", params: [5, 34] },
  { name: "PVT", label: "Price-volume trend" },
  { name: "EMV", label: "Ease of movement", params: [14, 9] },
  { name: "BIAS", label: "Bias", params: [6, 12, 24] },
  { name: "PSY", label: "Psychological line", params: [12, 6] },
  { name: "CR", label: "Energy (CR)", params: [26, 10, 20, 40, 60] },
  { name: "BRAR", label: "Sentiment (BRAR)", params: [26] },
  { name: "VR", label: "Volume ratio", params: [26, 6] },
  { name: "DMA", label: "Different of MA", params: [10, 50, 10] },
];
const ALL_INDICATORS = [...MAIN_INDICATORS, ...SUB_INDICATORS];
const isMain = (name: string) => MAIN_INDICATORS.some((i) => i.name === name);

type Tool = { overlay: string; label: string; icon: ComponentType<{ className?: string }> };
const TOOLS: Tool[] = [
  { overlay: "segment", label: "Trend line", icon: Slash },
  { overlay: "rayLine", label: "Ray", icon: TrendingUp },
  { overlay: "straightLine", label: "Extended line", icon: PenLine },
  { overlay: "horizontalStraightLine", label: "Horizontal line", icon: Minus },
  { overlay: "horizontalRayLine", label: "Horizontal ray", icon: MoveHorizontal },
  { overlay: "verticalStraightLine", label: "Vertical line", icon: MoveVertical },
  { overlay: "parallelStraightLine", label: "Parallel channel", icon: ChannelIcon },
  { overlay: "fibonacciLine", label: "Fibonacci retracement", icon: FibIcon },
  { overlay: "rectangle", label: "Rectangle", icon: Square },
  { overlay: "measure", label: "Measure (price & time range)", icon: Ruler },
  { overlay: "priceLine", label: "Price label", icon: PriceIcon },
  { overlay: "simpleAnnotation", label: "Note", icon: Type },
];

function ChannelIcon({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" className={className}>
      <path d="M3 15 15 3M9 21 21 9" />
    </svg>
  );
}
function FibIcon({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" className={className}>
      <path d="M3 4h18M3 9h18M3 14h18M3 20h18" strokeDasharray="0" />
      <path d="M5 20 19 4" strokeOpacity=".5" />
    </svg>
  );
}
function PriceIcon({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" className={className}>
      <path d="M3 12h10" />
      <path d="M13 8h8v8h-8z" />
    </svg>
  );
}

// ------------------------------------------------------------ preferences --

type Prefs = {
  symbol: string;
  exchange: string;
  underlying: string;
  interval: Interval;
  kind: ChartKind;
  indicators: string[];
  params: Record<string, number[]>;
  volume: boolean;
  trades: boolean;
  magnet: boolean;
};
const PREFS_KEY = "orion.chart.prefs";
const DEFAULT_PREFS: Prefs = {
  symbol: "NIFTY",
  exchange: "NSE_INDEX",
  underlying: "NIFTY",
  interval: "5m",
  kind: "candle_solid",
  indicators: ["EMA", "VWAP", "RSI"],
  params: {},
  volume: true,
  trades: true,
  magnet: true,
};
export function loadPrefs(): Prefs {
  try {
    const saved = JSON.parse(localStorage.getItem(PREFS_KEY) ?? "{}") as Partial<Prefs>;
    // Saved before volume was part of the chart: drop the separate volume panel everyone had by default.
    if (saved.volume === undefined && saved.indicators) saved.indicators = saved.indicators.filter((n) => n !== "VOL");
    return { ...DEFAULT_PREFS, ...saved };
  } catch {
    return DEFAULT_PREFS;
  }
}

const drawingsKey = (exchange: string, symbol: string) => `orion.chart.drawings.${exchange}:${symbol}`;
type SavedDrawing = Pick<OverlayCreate, "name" | "points" | "extendData" | "lock" | "visible" | "styles">;

// ------------------------------------------------------------------ utils --

const IST_MS = 5.5 * 3600_000;
const istDay = (ts: number) => Math.floor((ts + IST_MS) / 86_400_000);

/** Start of the bar a trade at `t` belongs to, or null when it's before the loaded history. */
function barAt(bars: KLineData[], t: number): KLineData | null {
  let lo = 0;
  let hi = bars.length - 1;
  if (hi < 0 || t < bars[0]!.timestamp) return null;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (bars[mid]!.timestamp <= t) lo = mid;
    else hi = mid - 1;
  }
  return bars[lo] ?? null;
}

const fmt = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined ? "–" : v.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits });

function splitTicker(ticker: string) {
  const i = ticker.indexOf(":");
  return { exchange: ticker.slice(0, i), sym: ticker.slice(i + 1) };
}

const isDark = () => document.documentElement.classList.contains("dark");

function useDarkMode() {
  const [dark, setDark] = useState(isDark);
  useEffect(() => {
    const obs = new MutationObserver(() => setDark(isDark()));
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => obs.disconnect();
  }, []);
  return dark;
}

// ------------------------------------------------------------------- page --

type Header = { last: number; change: number | null; pct: number | null; streamed?: boolean; live: boolean };

export function ChartsPage() {
  const [prefs, setPrefsState] = useState<Prefs>(loadPrefs);
  const [params, setParams] = useSearchParams();
  const dark = useDarkMode();
  const phone = usePhone();
  const [drawing, setDrawing] = useState(false); // phones: the drawing tools row is open
  const wrapRef = useRef<HTMLDivElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<Chart | null>(null);
  const rawRef = useRef<KLineData[]>([]); // un-transformed bars on the chart, oldest first
  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;
  const [dataVersion, setDataVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [source, setSource] = useState<string>("openalgo");
  const [header, setHeader] = useState<Header | null>(null);
  const [activeTool, setActiveTool] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [drawingsLocked, setDrawingsLocked] = useState(false);
  const [drawingsHidden, setDrawingsHidden] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);

  const setPrefs = useCallback((patch: Partial<Prefs>) => {
    setPrefsState((p) => {
      const next = { ...p, ...patch };
      try {
        localStorage.setItem(PREFS_KEY, JSON.stringify(next));
      } catch {
        /* private mode */
      }
      return next;
    });
  }, []);

  // A link like /charts?symbol=CRUDEOIL19JAN27FUT&exchange=MCX&interval=15m opens that chart.
  useEffect(() => {
    const symbol = params.get("symbol");
    const exchange = params.get("exchange");
    const interval = params.get("interval") as Interval | null;
    if (symbol && exchange) {
      setPrefs({
        symbol: symbol.toUpperCase(),
        exchange: exchange.toUpperCase(),
        underlying: (params.get("underlying") ?? symbol).toUpperCase(),
        ...(interval && INTERVALS.some((i) => i.key === interval) ? { interval } : {}),
      });
      setParams({}, { replace: true });
    }
  }, [params, setParams, setPrefs]);

  const transform = useCallback(
    (bars: KLineData[]) => (prefsRef.current.kind === "heikin_ashi" ? heikinAshi(bars) : bars),
    [],
  );

  const refreshHeader = useCallback((quote?: { streamed?: boolean }) => {
    const bars = rawRef.current;
    if (!bars.length) return setHeader(null);
    const last = bars[bars.length - 1]!;
    const iv = prefsRef.current.interval;
    let prevClose: number | null = null;
    if (["D", "W", "M"].includes(iv)) prevClose = bars.length > 1 ? bars[bars.length - 2]!.close : null;
    else {
      const today = istDay(last.timestamp);
      for (let i = bars.length - 1; i >= 0; i--) {
        const b = bars[i]!;
        if (istDay(b.timestamp) < today) {
          prevClose = b.close;
          break;
        }
      }
    }
    const change = prevClose !== null ? last.close - prevClose : null;
    setHeader({
      last: last.close,
      change,
      pct: change !== null && prevClose ? (change / prevClose) * 100 : null,
      streamed: quote?.streamed,
      live: sessionOpen(prefsRef.current.exchange),
    });
  }, []);

  // ---- chart lifecycle --------------------------------------------------
  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const chart = init(el, {
      timezone: "Asia/Kolkata",
      locale: "en-US",
      styles: chartStyles(isDark(), prefsRef.current.kind === "heikin_ashi" ? "candle_solid" : (prefsRef.current.kind as CandleType)),
    });
    if (!chart) return;
    chartRef.current = chart;
    chart.setBarSpace(8);
    chart.setOffsetRightDistance(60);

    let timers: number[] = [];
    let stopSocket = () => {};
    const loader: DataLoader = {
      getBars: async ({ type, symbol, period, callback }) => {
        const { exchange, sym } = splitTicker(symbol.ticker);
        const interval = intervalOf(period);
        const stale = () => chart.getSymbol()?.ticker !== symbol.ticker || intervalOf(chart.getPeriod() ?? period) !== interval;
        if (type === "init") {
          setLoading(true);
          setError(null);
        }
        try {
          if (type === "init") {
            const page = await fetchChartBars(sym, exchange, interval);
            if (stale()) return;
            rawRef.current = page.bars as KLineData[];
            setSource(page.source);
            callback(transform(rawRef.current), { forward: page.more, backward: false });
            if (!page.bars.length) setError("No candles for this instrument and timeframe.");
          } else if (type === "forward") {
            const first = rawRef.current[0]?.timestamp;
            const page = await fetchChartBars(sym, exchange, interval, first);
            if (stale()) return;
            const older = (page.bars as KLineData[]).filter((b) => !first || b.timestamp < first);
            rawRef.current = [...older, ...rawRef.current];
            callback(transform(rawRef.current).slice(0, older.length), { forward: page.more && older.length > 0, backward: false });
          } else {
            callback([], false);
          }
          refreshHeader();
          setDataVersion((v) => v + 1);
        } catch (e) {
          if (stale()) return;
          callback([], false);
          setError(e instanceof Error ? e.message : "Could not load candles");
        } finally {
          if (type === "init" && !stale()) setLoading(false);
        }
      },
      subscribeBar: ({ symbol, period, callback }) => {
        const { exchange, sym } = splitTicker(symbol.ticker);
        const iv = INTERVALS.find((i) => i.key === intervalOf(period))!;
        const push = (bar: KLineData) => callback(transform(rawRef.current).at(-1) ?? bar);
        // Ticks: move the last bar (or start the next one) with the live price. `volume` is the day's running
        // total from the stream; its growth since the previous tick goes into the current bar.
        stopSocket(); // a resubscribe without an unsubscribe must not leave the old socket open
        let dayVolume: number | null = null;
        const apply = (ltp: number | null | undefined, volume?: number | null) => {
          const bars = rawRef.current;
          const last = bars.at(-1);
          if (!ltp || ltp <= 0 || !last) return false;
          const added = volume != null && dayVolume != null && volume >= dayVolume ? volume - dayVolume : 0;
          if (volume != null) dayVolume = volume;
          const now = Date.now();
          let sameBar: boolean;
          let start = last.timestamp;
          if (iv.key === "D") sameBar = istDay(now) === istDay(last.timestamp);
          else if (iv.key === "W") sameBar = Math.floor((istDay(now) + 3) / 7) === Math.floor((istDay(last.timestamp) + 3) / 7);
          else if (iv.key === "M") {
            const a = new Date(now + IST_MS);
            const b = new Date(last.timestamp + IST_MS);
            sameBar = a.getUTCFullYear() === b.getUTCFullYear() && a.getUTCMonth() === b.getUTCMonth();
          } else {
            sameBar = now < last.timestamp + iv.ms;
            start = last.timestamp + Math.floor((now - last.timestamp) / iv.ms) * iv.ms;
          }
          if (sameBar) {
            bars[bars.length - 1] = {
              ...last,
              close: ltp,
              high: Math.max(last.high, ltp),
              low: Math.min(last.low, ltp),
              volume: (last.volume ?? 0) + added,
            };
          } else {
            if (["D", "W", "M"].includes(iv.key)) start = (istDay(now) * 86_400_000) - IST_MS;
            bars.push({ timestamp: start, open: ltp, high: ltp, low: ltp, close: ltp, volume: added });
          }
          push(bars[bars.length - 1]!);
          return true;
        };
        // Live ticks come over a WebSocket fed by the server's OpenAlgo stream. While it is down, poll instead.
        let socket: WebSocket | null = null;
        let socketLive = false;
        let retry = 0;
        let closed = false;
        const connect = () => {
          if (closed) return;
          const proto = location.protocol === "https:" ? "wss" : "ws";
          const ws = new WebSocket(`${proto}://${location.host}/api/chart/stream?symbol=${encodeURIComponent(sym)}&exchange=${encodeURIComponent(exchange)}`);
          socket = ws;
          ws.onmessage = (ev) => {
            let msg: { type?: string; ltp?: number | null; volume?: number | null };
            try {
              msg = JSON.parse(ev.data as string);
            } catch {
              return;
            }
            if (msg.type === "hello") {
              socketLive = true;
              retry = 0;
            } else if (msg.type === "tick" && chart.getSymbol()?.ticker === symbol.ticker && apply(msg.ltp, msg.volume)) {
              refreshHeader({ streamed: true });
            }
          };
          ws.onclose = (ev) => {
            socketLive = false;
            if (socket === ws) socket = null;
            if (closed || ev.code === 4503) return; // no stream on this server: polling carries on
            retry = Math.min(retry + 1, 6);
            reconnectTimer = window.setTimeout(connect, 1000 * 2 ** (retry - 1));
          };
        };
        let reconnectTimer = 0;
        connect();
        const tick = async () => {
          if (socketLive || !sessionOpen(exchange) || document.hidden) return;
          try {
            const q = await fetchChartQuote(sym, exchange);
            if (chart.getSymbol()?.ticker !== symbol.ticker) return;
            if (apply(q.ltp)) refreshHeader(q);
          } catch {
            /* a missed tick is fine */
          }
        };
        stopSocket = () => {
          closed = true;
          window.clearTimeout(reconnectTimer);
          socket?.close();
          socket = null;
        };
        // Every minute, re-read the newest page so completed bars carry the broker's exact OHLC and volume.
        const resync = async () => {
          if (!sessionOpen(exchange) || document.hidden) return;
          try {
            const page = await fetchChartBars(sym, exchange, iv.key);
            if (chart.getSymbol()?.ticker !== symbol.ticker) return;
            const fresh = page.bars as KLineData[];
            const bars = rawRef.current;
            for (const b of fresh.slice(-3)) {
              const i = bars.findIndex((x) => x.timestamp === b.timestamp);
              if (i >= 0) bars[i] = b;
              else if (!bars.length || b.timestamp > bars[bars.length - 1]!.timestamp) bars.push(b);
              const t = transform(bars);
              const at = bars.findIndex((x) => x.timestamp === b.timestamp);
              const bar = t[at];
              if (bar) callback(bar);
            }
            refreshHeader();
          } catch {
            /* next minute */
          }
        };
        timers = [window.setInterval(tick, 3000), window.setInterval(resync, 60_000)];
      },
      unsubscribeBar: () => {
        timers.forEach((t) => window.clearInterval(t));
        timers = [];
        stopSocket();
        stopSocket = () => {};
      },
    };
    chart.setDataLoader(loader);

    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(el);
    return () => {
      ro.disconnect();
      timers.forEach((t) => window.clearInterval(t));
      stopSocket();
      dispose(el);
      chartRef.current = null;
    };
  }, [refreshHeader, transform]);

  // Styles follow the app theme and the chart type.
  useEffect(() => {
    chartRef.current?.setStyles(chartStyles(dark, prefs.kind === "heikin_ashi" ? "candle_solid" : prefs.kind, phone));
  }, [dark, prefs.kind, phone]);

  // Symbol and timeframe: setting them reloads the data through the loader. Heikin-Ashi changes the data too.
  const haRef = useRef(prefs.kind === "heikin_ashi");
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const ticker = `${prefs.exchange}:${prefs.symbol}`;
    const period = INTERVALS.find((i) => i.key === prefs.interval)!.period;
    const ha = prefs.kind === "heikin_ashi";
    const symbolChanged = chart.getSymbol()?.ticker !== ticker;
    const periodChanged = intervalOf(chart.getPeriod() ?? { type: "year", span: 0 }) !== prefs.interval || !chart.getPeriod();
    if (symbolChanged) chart.setSymbol({ ticker, pricePrecision: 2, volumePrecision: 0 });
    if (periodChanged) chart.setPeriod(period);
    if (!symbolChanged && !periodChanged && haRef.current !== ha) chart.resetData();
    haRef.current = ha;
  }, [prefs.symbol, prefs.exchange, prefs.interval, prefs.kind]);

  // ---- volume -----------------------------------------------------------
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    if (!prefs.volume) chart.removeIndicator({ name: VOLUME });
    else if (!chart.getIndicators({ name: VOLUME }).length) chart.createIndicator({ name: VOLUME, paneId: "candle_pane" }, true);
  }, [prefs.volume]);

  // ---- indicators -------------------------------------------------------
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const want = new Set(prefs.indicators);
    const have = new Set(chart.getIndicators().map((i) => i.name));
    for (const name of have) if (name !== VOLUME && !want.has(name)) chart.removeIndicator({ name });
    for (const name of prefs.indicators) {
      const def = ALL_INDICATORS.find((d) => d.name === name);
      if (!def) continue;
      const calcParams = prefs.params[name] ?? def.params;
      if (!have.has(name)) {
        chart.createIndicator(
          { name, ...(calcParams ? { calcParams } : {}), ...(isMain(name) ? { paneId: "candle_pane" } : {}) },
          isMain(name),
        );
      } else if (calcParams) {
        chart.overrideIndicator({ name, calcParams });
      }
    }
  }, [prefs.indicators, prefs.params]);

  // ---- Orion's trades ---------------------------------------------------
  const trades = useChartTrades(prefs.symbol, prefs.exchange, prefs.underlying, prefs.trades);
  const amountsHidden = useAmountsHidden(); // the labels are drawn on a canvas, so CSS cannot blur them
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.removeOverlay({ groupId: "orion" });
    if (!prefs.trades || !trades.data?.length) return;
    const bars = rawRef.current;
    if (!bars.length) return;
    const lastTs = bars[bars.length - 1]!.timestamp;
    for (const t of trades.data) drawTrade(chart, bars, lastTs, t, amountsHidden);
  }, [trades.data, prefs.trades, dataVersion, amountsHidden]);

  // ---- drawings ---------------------------------------------------------
  const saveDrawings = useCallback(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const { exchange, symbol } = prefsRef.current;
    const list: SavedDrawing[] = chart
      .getOverlays({ groupId: "drawings" })
      .filter((o) => o.points.length > 0)
      .map((o) => ({ name: o.name, points: o.points.map((p) => ({ timestamp: p.timestamp, value: p.value })), extendData: o.extendData, lock: o.lock, visible: o.visible, styles: o.styles }));
    try {
      localStorage.setItem(drawingsKey(exchange, symbol), JSON.stringify(list));
    } catch {
      /* full */
    }
  }, []);

  const overlayEvents = useMemo(
    () => ({
      onDrawEnd: () => {
        setActiveTool(null);
        saveDrawings();
        return false;
      },
      onPressedMoveEnd: () => {
        saveDrawings();
        return false;
      },
      onRemoved: () => {
        saveDrawings();
        return false;
      },
      onSelected: (e: { overlay: { id: string } }) => {
        setSelected(e.overlay.id);
        return false;
      },
      onDeselected: () => {
        setSelected(null);
        return false;
      },
    }),
    [saveDrawings],
  );

  // Restore this symbol's drawings once its candles are on the chart.
  const restoredFor = useRef<string | null>(null);
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !rawRef.current.length) return;
    const key = drawingsKey(prefs.exchange, prefs.symbol);
    if (restoredFor.current === key) return;
    restoredFor.current = key;
    chart.removeOverlay({ groupId: "drawings" });
    setSelected(null);
    let saved: SavedDrawing[] = [];
    try {
      saved = JSON.parse(localStorage.getItem(key) ?? "[]");
    } catch {
      saved = [];
    }
    for (const d of saved) {
      chart.createOverlay({ ...d, groupId: "drawings", lock: d.lock || drawingsLocked, visible: !drawingsHidden && d.visible !== false, ...overlayEvents } as OverlayCreate);
    }
  }, [dataVersion, prefs.exchange, prefs.symbol, overlayEvents, drawingsLocked, drawingsHidden]);

  const startTool = (tool: Tool) => {
    const chart = chartRef.current;
    if (!chart) return;
    let extendData: unknown;
    if (tool.overlay === "simpleAnnotation") {
      const text = window.prompt("Note text");
      if (!text) return;
      extendData = text;
    }
    setActiveTool(tool.overlay);
    chart.createOverlay({
      name: tool.overlay,
      groupId: "drawings",
      mode: prefs.magnet ? "weak_magnet" : "normal",
      lock: drawingsLocked,
      extendData,
      ...overlayEvents,
    } as OverlayCreate);
  };

  const cancelTool = () => {
    const chart = chartRef.current;
    if (!chart) return;
    // An unfinished drawing has fewer points than it needs; drop it.
    for (const o of chart.getOverlays({ groupId: "drawings" })) if (o.currentStep !== -1) chart.removeOverlay({ id: o.id });
    setActiveTool(null);
  };

  const removeSelected = useCallback(() => {
    if (!selected) return;
    chartRef.current?.removeOverlay({ id: selected });
    setSelected(null);
    saveDrawings();
  }, [selected, saveDrawings]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (target.closest("input, textarea, [contenteditable]")) return;
      if ((e.key === "Delete" || e.key === "Backspace") && selected) {
        e.preventDefault();
        removeSelected();
      } else if (e.key === "Escape" && activeTool) cancelTool();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const clearDrawings = () => {
    if (!window.confirm("Delete every drawing on this symbol?")) return;
    chartRef.current?.removeOverlay({ groupId: "drawings" });
    setSelected(null);
    saveDrawings();
  };

  const toggleLock = () => {
    const next = !drawingsLocked;
    setDrawingsLocked(next);
    chartRef.current?.overrideOverlay({ groupId: "drawings", lock: next });
  };
  const toggleHidden = () => {
    const next = !drawingsHidden;
    setDrawingsHidden(next);
    chartRef.current?.overrideOverlay({ groupId: "drawings", visible: !next });
  };

  // ---- misc actions ------------------------------------------------------
  const screenshot = () => {
    const chart = chartRef.current;
    if (!chart) return;
    const url = chart.getConvertPictureUrl(true, "png", dark ? "#0a0a0a" : "#ffffff");
    const a = document.createElement("a");
    a.href = url;
    a.download = `${prefs.symbol}-${prefs.interval}-${new Date().toISOString().slice(0, 16).replace(/[:T]/g, "")}.png`;
    a.click();
  };

  useEffect(() => {
    const onFs = () => setFullscreen(document.fullscreenElement === wrapRef.current);
    document.addEventListener("fullscreenchange", onFs);
    return () => document.removeEventListener("fullscreenchange", onFs);
  }, []);
  const toggleFullscreen = () => {
    if (document.fullscreenElement) void document.exitFullscreen();
    else void wrapRef.current?.requestFullscreen();
  };

  const toggleIndicator = (name: string) => {
    setPrefs({
      indicators: prefs.indicators.includes(name) ? prefs.indicators.filter((n) => n !== name) : [...prefs.indicators, name],
    });
  };

  const choose = (i: { symbol: string; exchange: string; underlying?: string }) =>
    setPrefs({ symbol: i.symbol, exchange: i.exchange, underlying: i.underlying ?? i.symbol });

  const up = (header?.change ?? 0) >= 0;

  const tools = (
    <>
      <ToolButton label="Cursor (Esc)" active={!activeTool} onClick={cancelTool} icon={MousePointer2} />
      <div className="mx-1 h-6 w-px shrink-0 bg-border md:mx-0 md:my-1 md:h-px md:w-6" />
      {TOOLS.map((t) => (
        <ToolButton key={t.overlay} label={t.label} active={activeTool === t.overlay} onClick={() => startTool(t)} icon={t.icon} />
      ))}
      <div className="mx-1 h-6 w-px shrink-0 bg-border md:mx-0 md:my-1 md:h-px md:w-6" />
      <ToolButton label={prefs.magnet ? "Magnet on: snaps to OHLC" : "Magnet off"} active={prefs.magnet} onClick={() => setPrefs({ magnet: !prefs.magnet })} icon={Magnet} />
      <ToolButton label={drawingsLocked ? "Unlock drawings" : "Lock drawings"} active={drawingsLocked} onClick={toggleLock} icon={drawingsLocked ? Lock : LockOpen} />
      <ToolButton label={drawingsHidden ? "Show drawings" : "Hide drawings"} active={drawingsHidden} onClick={toggleHidden} icon={drawingsHidden ? EyeOff : Eye} />
      <ToolButton label="Delete selected drawing (Del)" disabled={!selected} onClick={removeSelected} icon={X} />
      <ToolButton label="Delete all drawings" onClick={clearDrawings} icon={Trash2} />
    </>
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="hidden md:block"><PageHeader title="Charts" /></div>
      <div ref={wrapRef} className="flex min-h-0 flex-1 flex-col bg-background">
        {/* toolbar */}
        {/* phones: symbol and price on one line, controls on a second */}
        <div className="flex flex-col border-b border-border md:flex-row md:flex-wrap md:items-center md:gap-1 md:px-3 md:py-1.5">
          <div className="flex items-center gap-1 px-2 pt-1 md:contents">
          <SymbolPicker current={prefs} onChoose={choose} />
          <div className="flex-1 md:order-1" />
          {header && (
            <div className="flex shrink-0 items-baseline gap-2 px-1 font-mono text-sm tabular-nums md:order-2 md:px-2">
              <span className="font-semibold">{fmt(header.last)}</span>
              {header.change !== null && (
                <span className={cn("text-xs", up ? "text-emerald-500" : "text-red-500")}>
                  <span className="hidden md:inline">{up ? "+" : ""}{fmt(header.change)} (</span>
                  {up ? "+" : ""}{fmt(header.pct)}%<span className="hidden md:inline">)</span>
                </span>
              )}
              <span
                className={cn("flex items-center gap-1 text-[10px] uppercase", header.live ? "text-emerald-500" : "text-muted-foreground")}
                title={header.live ? "Session open: the last candle follows the live price" : "Market closed"}
              >
                <span className={cn("size-1.5 rounded-full", header.live ? "animate-pulse bg-emerald-500" : "bg-muted-foreground")} />
                {header.live ? "live" : "closed"}
              </span>
            </div>
          )}
          <div className="flex items-center md:order-3">
            <span className="hidden md:block"><IconButton label="Save as image" onClick={screenshot} icon={Camera} /></span>
            {document.fullscreenEnabled && (
              <IconButton label={fullscreen ? "Exit full screen" : "Full screen"} onClick={toggleFullscreen} icon={fullscreen ? Minimize : Maximize} />
            )}
          </div>
          </div>
          <div className="flex items-center gap-1 overflow-x-auto px-2 pb-1 [scrollbar-width:none] md:contents [&::-webkit-scrollbar]:hidden">
          <Divider />
          <select value={prefs.interval} onChange={(e) => setPrefs({ interval: e.target.value as Interval })} aria-label="Timeframe"
                  className="h-10 shrink-0 rounded bg-accent px-2 font-mono text-sm font-semibold text-foreground md:hidden">
            {INTERVALS.map((i) => <option key={i.key} value={i.key}>{i.key}</option>)}
          </select>
          <div className="hidden shrink-0 items-center md:flex">
            {INTERVALS.map((i) => (
              <button
                key={i.key}
                type="button"
                onClick={() => setPrefs({ interval: i.key })}
                className={cn(
                  "h-7 rounded px-2 font-mono text-xs text-muted-foreground hover:bg-accent hover:text-foreground",
                  prefs.interval === i.key && "bg-accent font-semibold text-foreground",
                )}
              >
                {i.key}
              </button>
            ))}
          </div>
          <BarCountdown exchange={prefs.exchange} interval={prefs.interval} />
          <Divider />
          <ChartKindPicker value={prefs.kind} onChange={(kind) => setPrefs({ kind })} volume={prefs.volume} onVolume={(volume) => setPrefs({ volume })} />
          <IndicatorPicker
            active={prefs.indicators}
            params={prefs.params}
            onToggle={toggleIndicator}
            onParams={(name, p) => setPrefs({ params: { ...prefs.params, [name]: p } })}
          />
          <button
            type="button"
            onClick={() => setPrefs({ trades: !prefs.trades })}
            className={cn(
              "flex h-10 shrink-0 items-center gap-1.5 rounded px-2 text-xs whitespace-nowrap text-muted-foreground hover:bg-accent hover:text-foreground md:h-7",
              prefs.trades && "text-foreground",
            )}
            title="Show Orion's paper trades and open stops/targets"
          >
            <span className={cn("size-3 rounded-sm border", prefs.trades ? "border-emerald-500 bg-emerald-500" : "border-muted-foreground")} />
            <span className="hidden md:inline">Orion trades</span><span className="md:hidden">Trades</span>
            {prefs.trades && trades.data?.length ? <span className="font-mono text-[10px] text-muted-foreground">{trades.data.length}</span> : null}
          </button>
          <button type="button" onClick={() => { if (drawing) cancelTool(); setDrawing(!drawing); }} aria-expanded={drawing}
                  className={cn("flex h-10 shrink-0 items-center gap-1.5 rounded px-2 text-xs text-muted-foreground md:hidden", drawing && "bg-accent text-foreground")}>
            <PenLine className="size-4" /> Draw
          </button>
          <span className="shrink-0 md:hidden"><IconButton label="Save as image" onClick={screenshot} icon={Camera} /></span>
          </div>
        </div>
        {drawing && (
          <div className="flex items-center gap-0.5 overflow-x-auto border-b border-border px-2 py-0.5 [scrollbar-width:none] md:hidden [&::-webkit-scrollbar]:hidden">
            {tools}
          </div>
        )}

        <div className="flex min-h-0 flex-1">
          {/* drawing tools */}
          <div className="hidden w-10 shrink-0 flex-col items-center gap-0.5 overflow-y-auto border-r border-border py-1.5 md:flex">
            {tools}
          </div>

          <div className="relative min-h-0 min-w-0 flex-1">
            <div ref={boxRef} className="absolute inset-0" />
            {loading && (
              <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                <span className="rounded bg-background/80 px-3 py-1.5 text-xs text-muted-foreground">Loading {prefs.symbol}…</span>
              </div>
            )}
            {error && !loading && (
              <div className="absolute inset-x-0 top-10 flex justify-center">
                <span className="max-w-lg rounded border border-red-500/30 bg-red-500/10 px-3 py-1.5 text-xs text-red-600 dark:text-red-300">{error}</span>
              </div>
            )}
            {source === "recorded" && !loading && (
              <span className="absolute bottom-8 left-2 rounded bg-amber-500/15 px-2 py-0.5 text-[10px] text-amber-700 dark:text-amber-300">
                Recorded candles (contract no longer listed by the broker)
              </span>
            )}
            {activeTool && (
              <span className="absolute top-2 left-1/2 -translate-x-1/2 rounded bg-foreground/85 px-2 py-1 text-[11px] text-background">
                {TOOLS.find((t) => t.overlay === activeTool)?.label}: {phone ? "tap the chart to place points" : "click on the chart to place points · Esc to cancel"}
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------- trade drawing --

function drawTrade(chart: Chart, bars: KLineData[], lastTs: number, t: ChartTrade, amountsHidden: boolean) {
  const opened = Date.parse(t.opened_at);
  const closed = t.closed_at ? Date.parse(t.closed_at) : null;
  const entryBar = barAt(bars, opened);
  if (!entryBar && !(closed === null)) return; // a closed trade from before the loaded history
  const isOption = !t.on_chart;
  // Option trades on an index or commodity chart: placed at the underlying's level, labelled with the contract.
  const dirSide: "BUY" | "SELL" = isOption
    ? ((t.index_side as "BUY" | "SELL" | null) ?? (t.symbol.endsWith("PE") ? "SELL" : "BUY"))
    : t.side;
  const entryValue = isOption ? (t.index_entry ?? t.entry_spot ?? entryBar?.close) : t.entry_price;
  const contract = isOption ? t.symbol.replace(/^[A-Z]+?(\d{2}[A-Z]{3}\d{2})/, "") : "";
  const crypto = t.source === "crypto";
  const rule = crypto ? ` · ${t.strategy === "ema20_50" ? "EMA 20/50" : "Donchian"}` : "";
  const label = isOption ? `${t.side} ${contract} @ ${fmt(t.entry_price)}` : `${t.side} ${t.qty} @ ${fmt(t.entry_price)}${rule}`;
  const pnl = t.net_pnl;
  const money = (v: number) =>
    crypto
      ? `${v >= 0 ? "+" : "−"}${Math.abs(v).toLocaleString("en-US", { maximumFractionDigits: 2 })} USDT`
      : `${v >= 0 ? "+" : "−"}₹${Math.abs(v).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
  const exitBar = closed !== null ? barAt(bars, closed) : null;
  const exitValue = closed !== null ? (isOption ? exitBar?.close : (t.exit_price ?? undefined)) : undefined;
  const exitLabel =
    closed !== null
      ? `${(t.exit_reason ?? "exit").replace(/_/g, " ")}${pnl !== null && !amountsHidden ? ` ${money(pnl)}` : ""}`
      : undefined;

  if (entryBar && entryValue !== undefined) {
    const points = [{ timestamp: entryBar.timestamp, value: entryValue }];
    if (exitBar && exitValue !== undefined) points.push({ timestamp: exitBar.timestamp, value: exitValue });
    chart.createOverlay({
      name: "orionTrade",
      groupId: "orion",
      lock: true,
      zLevel: 10,
      points,
      extendData: { side: dirSide, label, exitLabel, win: pnl === null ? undefined : pnl > 0, open: closed === null } satisfies TradeMark,
    });
  }

  if (closed === null) {
    const levels: [number | null | undefined, LevelMark][] = isOption
      ? [
          [t.index_stop, { label: `SL ${fmt(t.index_stop)} · ${contract}`, color: DOWN, dashed: true }],
          [t.index_target, { label: `Target ${fmt(t.index_target)} · ${contract}`, color: UP, dashed: true }],
        ]
      : [
          [t.entry_price, { label: `Entry ${fmt(t.entry_price)}`, color: "#3b82f6" }],
          [t.stop, { label: `SL ${fmt(t.stop)}`, color: DOWN, dashed: true }],
          [t.target, { label: `Target ${fmt(t.target)}`, color: UP, dashed: true }],
        ];
    for (const [value, mark] of levels) {
      if (value === null || value === undefined) continue;
      chart.createOverlay({ name: "orionLevel", groupId: "orion", lock: true, points: [{ timestamp: lastTs, value }], extendData: mark });
    }
  }
}

// ------------------------------------------------------------- components --

function Divider() {
  return <div className="mx-1 hidden h-5 w-px bg-border sm:block" />;
}

function IconButton({ label, onClick, icon: Icon }: { label: string; onClick: () => void; icon: ComponentType<{ className?: string }> }) {
  return (
    <button type="button" onClick={onClick} title={label} aria-label={label} className="flex size-10 items-center justify-center rounded text-muted-foreground hover:bg-accent hover:text-foreground md:size-7">
      <Icon className="size-4" />
    </button>
  );
}

function ToolButton({
  label,
  onClick,
  icon: Icon,
  active,
  disabled,
}: {
  label: string;
  onClick: () => void;
  icon: ComponentType<{ className?: string }>;
  active?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      aria-label={label}
      disabled={disabled}
      className={cn(
        "flex size-10 shrink-0 items-center md:size-8 justify-center rounded text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-30 disabled:hover:bg-transparent",
        active && "bg-accent text-foreground",
      )}
    >
      <Icon className="size-4" />
    </button>
  );
}

function SymbolPicker({ current, onChoose }: { current: Prefs; onChoose: (i: { symbol: string; exchange: string; underlying?: string }) => void }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [results, setResults] = useState<{ symbol: string; exchange: string; name: string | null }[]>([]);
  const [searching, setSearching] = useState(false);
  const followed = useChartInstruments();

  useEffect(() => {
    if (!open) return;
    const text = q.trim();
    if (text.length < 2) {
      setResults([]);
      return;
    }
    const id = window.setTimeout(async () => {
      setSearching(true);
      try {
        setResults(await searchSymbols(text));
      } catch {
        setResults([]);
      } finally {
        setSearching(false);
      }
    }, 300);
    return () => window.clearTimeout(id);
  }, [q, open]);

  const groups = useMemo(() => {
    const list = followed.data ?? [];
    const f = q.trim().toUpperCase();
    const hit = (i: ChartInstrument) => !f || i.symbol.includes(f) || i.label.toUpperCase().includes(f) || i.underlying.includes(f);
    const out = new Map<string, ChartInstrument[]>();
    for (const i of list.filter(hit)) out.set(i.group, [...(out.get(i.group) ?? []), i]);
    return [...out.entries()];
  }, [followed.data, q]);

  const pick = (i: { symbol: string; exchange: string; underlying?: string }) => {
    onChoose(i);
    setOpen(false);
    setQ("");
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button type="button" className="flex h-10 min-w-0 items-center gap-1.5 rounded px-2 hover:bg-accent md:h-7">
          <Search className="size-3.5 text-muted-foreground" />
          <span className="truncate font-mono text-sm font-semibold">{current.symbol}</span>
          <span className="hidden text-[10px] text-muted-foreground sm:inline">{current.exchange}</span>
          <ChevronDown className="size-3 text-muted-foreground" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[min(26rem,calc(100vw-1rem))] p-0">
        <div className="border-b border-border p-2">
          <input
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                const first = groups[0]?.[1][0] ?? results[0];
                if (first) pick(first);
              }
            }}
            placeholder="Search followed instruments or any symbol (NIFTY, CRUDEOIL, RELIANCE…)"
            className="h-8 w-full rounded border border-input bg-transparent px-2 text-sm outline-none focus:border-ring"
          />
        </div>
        <div className="max-h-[60vh] overflow-y-auto py-1">
          {followed.isLoading && <p className="px-3 py-2 text-xs text-muted-foreground">Loading followed instruments…</p>}
          {groups.map(([group, items]) => (
            <div key={group} className="py-1">
              <p className="px-3 pb-1 font-mono text-[10px] tracking-wider text-muted-foreground uppercase">{group}</p>
              {items.map((i) => (
                <button
                  key={`${i.exchange}:${i.symbol}`}
                  type="button"
                  onClick={() => pick(i)}
                  className={cn(
                    "flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-accent",
                    i.symbol === current.symbol && i.exchange === current.exchange && "bg-accent/60",
                  )}
                >
                  <span className="min-w-0 flex-1 truncate">
                    <span className="font-mono text-sm">{i.symbol}</span>
                    {i.label !== i.symbol && <span className="ml-2 text-xs text-muted-foreground">{i.label}</span>}
                  </span>
                  <span className="max-w-[45%] truncate text-[10px] text-muted-foreground" title={i.followed_by.join(", ")}>
                    {i.followed_by.join(" · ")}
                  </span>
                  <span className="w-16 shrink-0 text-right font-mono text-[10px] text-muted-foreground">{i.exchange}</span>
                </button>
              ))}
            </div>
          ))}
          {q.trim().length >= 2 && (
            <div className="border-t border-border py-1">
              <p className="px-3 pb-1 font-mono text-[10px] tracking-wider text-muted-foreground uppercase">
                All symbols {searching && "· searching…"}
              </p>
              {results.map((r) => (
                <button
                  key={`${r.exchange}:${r.symbol}`}
                  type="button"
                  onClick={() => pick(r)}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-accent"
                >
                  <span className="min-w-0 flex-1 truncate">
                    <span className="font-mono text-sm">{r.symbol}</span>
                    {r.name && <span className="ml-2 text-xs text-muted-foreground">{r.name}</span>}
                  </span>
                  <span className="w-16 shrink-0 text-right font-mono text-[10px] text-muted-foreground">{r.exchange}</span>
                </button>
              ))}
              {!searching && results.length === 0 && <p className="px-3 py-1.5 text-xs text-muted-foreground">No matches.</p>}
            </div>
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}

function ChartKindPicker({ value, onChange, volume, onVolume }: {
  value: ChartKind;
  onChange: (k: ChartKind) => void;
  volume: boolean;
  onVolume: (on: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button type="button" className="flex h-10 shrink-0 items-center gap-1 rounded px-2 text-xs text-muted-foreground hover:bg-accent hover:text-foreground md:h-7" title="Chart type">
          <ChartCandlestick className="size-4" />
          <span className="hidden lg:inline">{CHART_KINDS.find((k) => k.key === value)?.label}</span>
          <ChevronDown className="size-3" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-48 p-1">
        {CHART_KINDS.map((k) => (
          <button
            key={k.key}
            type="button"
            onClick={() => {
              onChange(k.key);
              setOpen(false);
            }}
            className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
          >
            <Check className={cn("size-3.5", value !== k.key && "invisible")} />
            {k.label}
          </button>
        ))}
        <button type="button" role="switch" aria-checked={volume} onClick={() => onVolume(!volume)}
                className="mt-1 flex w-full items-center gap-2 border-t border-border px-2 pt-2 pb-1.5 text-left text-sm hover:bg-accent">
          <Check className={cn("size-3.5", !volume && "invisible")} />
          Volume bars
        </button>
      </PopoverContent>
    </Popover>
  );
}

function IndicatorPicker({
  active,
  params,
  onToggle,
  onParams,
}: {
  active: string[];
  params: Record<string, number[]>;
  onToggle: (name: string) => void;
  onParams: (name: string, p: number[]) => void;
}) {
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const match = (d: IndicatorDef) => !q || `${d.name} ${d.label}`.toLowerCase().includes(q.toLowerCase());
  const row = (d: IndicatorDef) => {
    const on = active.includes(d.name);
    const p = params[d.name] ?? d.params;
    return (
      <div key={d.name} className="group flex items-center gap-1 rounded hover:bg-accent">
        <button type="button" onClick={() => onToggle(d.name)} className="flex min-w-0 flex-1 items-center gap-2 px-2 py-1.5 text-left text-sm">
          <Check className={cn("size-3.5 shrink-0 text-emerald-500", !on && "invisible")} />
          <span className="truncate">{d.label}</span>
          {p && <span className="shrink-0 font-mono text-[10px] text-muted-foreground">{p.join(", ")}</span>}
        </button>
        {p && on && (
          <button
            type="button"
            onClick={() => setEditing(editing === d.name ? null : d.name)}
            title="Settings"
            className="mr-1 flex size-6 items-center justify-center rounded text-muted-foreground hover:bg-background hover:text-foreground"
          >
            <SlidersHorizontal className="size-3.5" />
          </button>
        )}
        {editing === d.name && p && (
          <ParamEditor
            value={p}
            onSave={(v) => {
              onParams(d.name, v);
              setEditing(null);
            }}
            onReset={d.params ? () => {
              onParams(d.name, d.params!);
              setEditing(null);
            } : undefined}
          />
        )}
      </div>
    );
  };
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button type="button" className="flex h-10 shrink-0 items-center gap-1 rounded px-2 text-xs text-muted-foreground hover:bg-accent hover:text-foreground md:h-7">
          <span className="font-serif text-sm italic">ƒx</span>
          <span className="hidden sm:inline">Indicators</span>
          {active.length > 0 && <span className="font-mono text-[10px]">{active.length}</span>}
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[min(24rem,calc(100vw-1rem))] p-0">
        <div className="border-b border-border p-2">
          <input
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search indicators"
            className="h-8 w-full rounded border border-input bg-transparent px-2 text-sm outline-none focus:border-ring"
          />
        </div>
        <div className="max-h-[60vh] overflow-y-auto p-1">
          <p className="px-2 pt-1 pb-0.5 font-mono text-[10px] tracking-wider text-muted-foreground uppercase">On the price chart</p>
          {MAIN_INDICATORS.filter(match).map(row)}
          <p className="px-2 pt-2 pb-0.5 font-mono text-[10px] tracking-wider text-muted-foreground uppercase">Below the chart</p>
          {SUB_INDICATORS.filter(match).map(row)}
        </div>
      </PopoverContent>
    </Popover>
  );
}

function ParamEditor({ value, onSave, onReset }: { value: number[]; onSave: (v: number[]) => void; onReset?: () => void }) {
  const [text, setText] = useState(value.join(", "));
  const parsed = text
    .split(/[,\s]+/)
    .filter(Boolean)
    .map(Number);
  const valid = parsed.length > 0 && parsed.every((n) => Number.isFinite(n) && n > 0);
  return (
    <div className="absolute right-2 z-10 mt-20 flex items-center gap-1 rounded border border-border bg-popover p-1.5 shadow-md">
      <input
        autoFocus
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && valid && onSave(parsed)}
        className="h-7 w-32 rounded border border-input bg-transparent px-2 font-mono text-xs outline-none focus:border-ring"
        aria-label="Parameters, comma separated"
      />
      <button type="button" disabled={!valid} onClick={() => onSave(parsed)} className="h-7 rounded bg-primary px-2 text-xs text-primary-foreground disabled:opacity-40">
        Apply
      </button>
      {onReset && (
        <button type="button" onClick={onReset} className="h-7 rounded px-2 text-xs text-muted-foreground hover:bg-accent">
          Reset
        </button>
      )}
    </div>
  );
}

