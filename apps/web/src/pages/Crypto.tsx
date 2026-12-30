import { RefreshCw } from "lucide-react";
import { Link } from "react-router-dom";

import {
  type CrSignal,
  type CrState,
  useConfig,
  useCrBook,
  useCrEvaluateNow,
  useCrRuns,
  useCrSignals,
} from "@/api/client";
import { Page, SectionTitle } from "@/components/layout/Layout";
import { Pnl } from "@/components/trading/bits";
import { Stat, StatStrip } from "@/components/trading/Stats";
import { Button } from "@/components/ui/button";
import { Private, PrivateText } from "@/components/trading/Private";
import { cn, timeAgo } from "@/lib/utils";

const RULES: Record<string, string> = { donchian55: "Donchian", ema20_50: "EMA 20/50" };
const usdt = (n: number) => (
  <Private>{`${n < 0 ? "−" : ""}${Math.abs(n).toLocaleString("en-US", { maximumFractionDigits: 2 })} USDT`}</Private>
);
const px = (n: number | null | undefined) =>
  n == null ? "—" : n.toLocaleString("en-US", { maximumFractionDigits: n >= 1000 ? 1 : n >= 10 ? 2 : 4 });
const coin = (s: string) => s.replace(/USDFUT$/, "");
const utc = (iso: string) => `${new Date(iso).toISOString().slice(5, 16).replace("T", " ")} UTC`;
const TH = "py-2 font-medium";
const HEAD = "border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase";
const ROW = "border-b border-border/60";

const SIGNAL_STATUS: Record<CrSignal["status"], string> = {
  pending: "text-[var(--status-trade-reduced)]",
  filled: "text-pnl-up",
  done: "text-foreground",
  skipped: "text-muted-foreground",
  vetoed: "text-pnl-down",
  failed: "text-destructive",
};

type Cfg = {
  enabled: boolean; timeframe: string; donchian_bars: number; ema_fast: number; ema_slow: number; stop_atr: number;
  capital_usdt: number; risk_per_trade_pct: number; use_agents: boolean; symbols: string[];
};

function Quiet({ children }: { children: React.ReactNode }) {
  return <p className="border-y border-border py-4 text-sm text-muted-foreground">{children}</p>;
}

function chartLink(symbol: string) {
  return `/charts?symbol=${symbol}&exchange=CRYPTO&interval=4h`;
}

function verdict(s: CrState, holding: "BUY" | "SELL" | undefined) {
  if (holding) {
    const ends = holding === "BUY" ? s.exit_long : s.exit_short;
    return ends
      ? { text: `exit signal: closing the ${holding === "BUY" ? "long" : "short"}`, cls: "text-pnl-down" }
      : { text: `holding ${holding === "BUY" ? "long" : "short"}`, cls: "text-pnl-up" };
  }
  if (s.entry) return { text: `${s.entry === "BUY" ? "long" : "short"} signal`, cls: s.entry === "BUY" ? "text-pnl-up" : "text-pnl-down" };
  return { text: "flat: no fresh signal", cls: "text-muted-foreground" };
}

function levels(s: CrState) {
  const d = s.detail;
  if (s.strategy === "donchian55") return `${px(d.channel_low)} – ${px(d.channel_high)}`;
  return `${px(d.ema_fast)} / ${px(d.ema_slow)}`;
}

export function CryptoPage() {
  const book = useCrBook();
  const signals = useCrSignals();
  const runs = useCrRuns();
  const evaluate = useCrEvaluateNow();
  const cfg = useConfig<Cfg>("crypto");
  const c = cfg.data?.data;
  const b = book.data;
  const latest = runs.data?.[0];
  const lastGood = runs.data?.find((r) => r.status === "succeeded" && Object.keys(r.states).length);
  const running = latest?.status === "running" || evaluate.isPending;
  const holding = new Map((b?.open ?? []).map((p) => [`${p.symbol}/${p.strategy}`, p.side]));

  return (
    <Page
      title="Crypto"
      actions={
        <Button size="sm" variant="outline" disabled={running || !b?.configured} onClick={() => evaluate.mutate()}>
          <RefreshCw className={cn("size-3.5", running && "animate-spin")} /> {running ? "Reading…" : "Read the last bar"}
        </Button>
      }
    >
      <p className="mb-6 text-sm text-muted-foreground">
        A paper desk on {(c?.symbols ?? ["BTCUSDFUT", "ETHUSDFUT", "SOLUSDFUT"]).map(coin).join(", ")} perpetual futures
        from the crypto OpenAlgo, around the clock. After every {c?.timeframe ?? "4h"} bar closes, two trend rules run side
        by side, each with its own {usdt(c?.capital_usdt ?? 10000)} book: a {c?.donchian_bars ?? 55}-bar Donchian breakout
        (exit on a break of the opposite {Math.floor((c?.donchian_bars ?? 55) / 2)}-bar channel) and an EMA{" "}
        {c?.ema_fast ?? 20}/{c?.ema_slow ?? 50} cross (exit on the opposite cross), long or short, with a{" "}
        {c?.stop_atr ?? 2} ATR initial stop checked every minute. Each trade risks {c?.risk_per_trade_pct ?? 0.25}% of its
        book{c?.use_agents === false ? "" : " and the Crypto Analyst reviews every entry"}. Fills pay the taker fee, and
        open positions pay or earn funding every 8 hours at CoinDCX's live rate. In the 2023–26 research only 4h
        trend-following survived fees: about +0.1 to +0.25R a trade, roughly 30% winners, paid for by a few big trends.
        {c && !c.enabled && <span className="ml-2 text-destructive">The desk is switched off in config.</span>}
        {b && !b.configured && (
          <span className="ml-2 text-destructive">No crypto OpenAlgo key is configured on the server.</span>
        )}
        {evaluate.error && <span className="ml-2 text-destructive">{evaluate.error.message}</span>}
      </p>

      <StatStrip>
        {(b?.rules ?? []).map((r) => (
          <Stat
            key={r.strategy}
            label={RULES[r.strategy] ?? r.strategy}
            value={usdt(r.equity)}
            sub={<>{r.trades} trades{r.trades ? ` · ${Math.round((r.wins / r.trades) * 100)}% won` : ""} · realised {usdt(r.realized)} · open {usdt(r.unrealized)} · fees {usdt(r.fees)} · funding {usdt(r.funding)}</>}
          />
        ))}
      </StatStrip>

      <div className="mt-8">
        <SectionTitle>{`Rules at the last bar${lastGood ? ` (${utc(lastGood.bar_ts)})` : ""}`}</SectionTitle>
      </div>
      {!lastGood ? (
        <Quiet>Not read yet. The desk reads each bar about 20 seconds after it closes, or use the button above.</Quiet>
      ) : (
        <table className="w-full text-sm">
          <thead className={HEAD}>
            <tr><th className={TH}>Contract</th><th className={TH}>Rule</th><th className={TH}>Close</th>
              <th className={TH}>Channel / EMAs</th><th className={TH}>ATR</th><th className={TH}>Verdict</th></tr>
          </thead>
          <tbody>
            {Object.entries(lastGood.states).map(([key, s]) => {
              const v = verdict(s, holding.get(key));
              const sym = key.split("/")[0]!;
              return (
                <tr key={key} className={ROW}>
                  <td className="py-2 font-medium"><Link className="hover:underline" to={chartLink(sym)}>{coin(sym)}</Link></td>
                  <td>{RULES[s.strategy] ?? s.strategy}</td>
                  <td className="font-mono">{px(s.close)}</td>
                  <td className="font-mono">{levels(s)}</td>
                  <td className="font-mono">{px(s.atr)}</td>
                  <td className={v.cls}>{v.text}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      <div className="mt-8"><SectionTitle>Open positions</SectionTitle></div>
      {!b?.open.length ? (
        <Quiet>No open positions.</Quiet>
      ) : (
        <table className="w-full text-sm">
          <thead className={HEAD}>
            <tr><th className={TH}>Contract</th><th className={TH}>Rule</th><th className={TH}>Side</th><th className={TH}>Qty</th>
              <th className={TH}>Entry</th><th className={TH}>Stop</th><th className={TH}>Last</th><th className={TH}>P&L</th>
              <th className={TH}>Funding</th><th className={TH}>Opened</th></tr>
          </thead>
          <tbody>
            {b.open.map((p) => (
              <tr key={p.id} className={ROW}>
                <td className="py-2 font-medium"><Link className="hover:underline" to={chartLink(p.symbol)}>{coin(p.symbol)}</Link></td>
                <td>{RULES[p.strategy] ?? p.strategy}</td>
                <td className={p.side === "BUY" ? "text-pnl-up" : "text-pnl-down"}>{p.side === "BUY" ? "long" : "short"}</td>
                <td className="font-mono">{p.qty}</td>
                <td className="font-mono">{px(p.entry_price)}</td>
                <td className="font-mono">{px(p.stop)}</td>
                <td className="font-mono">{px(p.last_price)}</td>
                <td><Pnl value={p.unrealized ?? 0} /></td>
                <td className="font-mono text-muted-foreground">{usdt(p.funding ?? 0)}</td>
                <td className="text-muted-foreground">{timeAgo(p.entry_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-8"><SectionTitle>Signals</SectionTitle></div>
      {!signals.data?.length ? (
        <Quiet>No signals yet. Expect roughly one or two a week across the three contracts and both rules.</Quiet>
      ) : (
        <table className="w-full text-sm">
          <thead className={HEAD}>
            <tr><th className={TH}>Bar</th><th className={TH}>Contract</th><th className={TH}>Rule</th><th className={TH}>Action</th>
              <th className={TH}>Why</th><th className={TH}>Status</th></tr>
          </thead>
          <tbody>
            {signals.data.map((s) => (
              <tr key={s.id} className={ROW}>
                <td className="py-2 font-mono">{utc(s.bar_ts)}</td>
                <td>{coin(s.symbol)} <span className="font-mono text-muted-foreground">{px(s.close)}</span></td>
                <td>{RULES[s.strategy] ?? s.strategy}</td>
                <td className={s.action === "enter" ? (s.side === "BUY" ? "text-pnl-up" : "text-pnl-down") : ""}>
                  {s.action === "enter" ? (s.side === "BUY" ? "go long" : "go short") : "close"}
                </td>
                <td className="text-muted-foreground">{s.reason}</td>
                <td className={SIGNAL_STATUS[s.status]}>
                  {s.status}
                  {s.status_reason && <span className="ml-1 text-xs text-muted-foreground">· <PrivateText text={s.status_reason} /></span>}
                  {s.review?.mode === "agent" && s.review.note && (
                    <div className="text-xs text-muted-foreground">Analyst: <PrivateText text={s.review.note} /></div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-8"><SectionTitle>Closed trades</SectionTitle></div>
      {!b?.closed.length ? (
        <Quiet>No closed trades yet.</Quiet>
      ) : (
        <table className="w-full text-sm">
          <thead className={HEAD}>
            <tr><th className={TH}>Contract</th><th className={TH}>Rule</th><th className={TH}>Side</th><th className={TH}>Entry</th>
              <th className={TH}>Exit</th><th className={TH}>Net</th><th className={TH}>Fees · funding</th><th className={TH}>Why</th>
              <th className={TH}>Closed</th></tr>
          </thead>
          <tbody>
            {b.closed.map((p) => (
              <tr key={p.id} className={ROW}>
                <td className="py-2 font-medium">{coin(p.symbol)}</td>
                <td>{RULES[p.strategy] ?? p.strategy}</td>
                <td className={p.side === "BUY" ? "text-pnl-up" : "text-pnl-down"}>{p.side === "BUY" ? "long" : "short"}</td>
                <td className="font-mono">{px(p.entry_price)}</td>
                <td className="font-mono">{px(p.exit_price)}</td>
                <td><Pnl value={p.net_pnl ?? 0} /></td>
                <td className="font-mono text-xs text-muted-foreground">{usdt(-(p.fees ?? 0))} · {usdt(p.funding ?? 0)}</td>
                <td className="text-muted-foreground">{p.exit_reason === "stop" ? "stop hit" : "trend over"}</td>
                <td className="text-muted-foreground">{p.exit_at ? timeAgo(p.exit_at) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-8"><SectionTitle>Bar readings</SectionTitle></div>
      {!runs.data?.length ? (
        <Quiet>No readings yet.</Quiet>
      ) : (
        <ul className="text-sm">
          {runs.data.slice(0, 12).map((r) => (
            <li key={r.id} className={cn(ROW, "flex gap-4 py-2")}>
              <span className="font-mono">{utc(r.bar_ts)}</span>
              <span className={r.status === "failed" ? "text-destructive" : "text-muted-foreground"}>{r.status.replace("_", " ")}</span>
              <span>{r.signals} signals</span>
              <span className="ml-auto text-muted-foreground"><PrivateText text={r.error ?? r.notes.at(-1)} /> · {timeAgo(r.started_at)}</span>
            </li>
          ))}
        </ul>
      )}
    </Page>
  );
}
