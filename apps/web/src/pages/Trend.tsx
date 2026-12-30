import { RefreshCw } from "lucide-react";

import {
  type TrdSignal,
  type TrdState,
  useConfig,
  useTrdBook,
  useTrdEvaluateNow,
  useTrdRuns,
  useTrdSignals,
} from "@/api/client";
import { Page, SectionTitle } from "@/components/layout/Layout";
import { Pnl, price } from "@/components/trading/bits";
import { Stat, StatStrip } from "@/components/trading/Stats";
import { Button } from "@/components/ui/button";
import { PrivateText, rupees } from "@/components/trading/Private";
import { cn, timeAgo } from "@/lib/utils";

const num = (n: number | null | undefined) => (n == null ? "—" : n.toLocaleString("en-IN", { maximumFractionDigits: 2 }));
const TH = "py-2 font-medium";
const HEAD = "border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase";
const ROW = "border-b border-border/60";

const SIGNAL_STATUS: Record<TrdSignal["status"], string> = {
  pending: "text-[var(--status-trade-reduced)]",
  filled: "text-pnl-up",
  done: "text-foreground",
  skipped: "text-muted-foreground",
  expired: "text-muted-foreground line-through",
};

type Cfg = {
  enabled: boolean; scan_time: string; entry_time: string; stake_pct: number; capital_inr: number; min_dte: number;
  max_dte: number; roll_dte: number; max_itm_pct: number; ema_fast: number; ema_slow: number; trail_atr: number;
};

function Quiet({ children }: { children: React.ReactNode }) {
  return <p className="border-y border-border py-4 text-sm text-muted-foreground">{children}</p>;
}

function StateRow({ s }: { s: TrdState }) {
  const verdict = s.in_trade_since
    ? s.exit
      ? { text: `exit next session: ${s.exit_reason}`, cls: "text-pnl-down" }
      : { text: `holding since ${s.in_trade_since}`, cls: "text-pnl-up" }
    : s.crossed_up
      ? { text: "trend turned up: buy next session", cls: "text-pnl-up" }
      : s.up
        ? { text: "uptrend, but it started before a fresh cross: waiting for the next one", cls: "text-muted-foreground" }
        : { text: "downtrend: flat", cls: "text-muted-foreground" };
  return (
    <tr className={ROW}>
      <td className="py-2 font-medium">{s.symbol}</td>
      <td className="font-mono">{num(s.close)}</td>
      <td className={cn("font-mono", s.up ? "text-pnl-up" : "text-pnl-down")}>
        {num(Math.round(s.ema_fast))} / {num(Math.round(s.ema_slow))}
      </td>
      <td className="font-mono">{(s.atr_pct * 100).toFixed(2)}%</td>
      <td className="font-mono">{s.trail ? num(Math.round(s.trail)) : "—"}</td>
      <td className={verdict.cls}>{verdict.text}</td>
    </tr>
  );
}

export function TrendPage() {
  const book = useTrdBook();
  const signals = useTrdSignals();
  const runs = useTrdRuns();
  const evaluate = useTrdEvaluateNow();
  const cfg = useConfig<Cfg>("trend");
  const c = cfg.data?.data;
  const b = book.data;
  const latest = runs.data?.[0];
  const lastGood = runs.data?.find((r) => r.status === "succeeded");
  const running = latest?.status === "running" || evaluate.isPending;

  return (
    <Page
      title="Index trend"
      actions={
        <Button size="sm" variant="outline" disabled={running} onClick={() => evaluate.mutate()}>
          <RefreshCw className={cn("size-3.5", running && "animate-spin")} /> {running ? "Reading…" : "Read today's close"}
        </Button>
      }
    >
      <p className="mb-6 text-sm text-muted-foreground">
        A paper desk. Every trading day from {c?.scan_time ?? "15:45"} Orion reads the closes of NIFTY and BANKNIFTY. When
        the {c?.ema_fast ?? 10}-day average crosses above the {c?.ema_slow ?? 50}-day, it buys at{" "}
        {c?.entry_time ?? "15:15"} the next session the deepest in-the-money call (up to {c?.max_itm_pct ?? 5}%) whose lot
        fits {c?.stake_pct ?? 25}% of capital, {c?.min_dte ?? 30}–{c?.max_dte ?? 75} days out. It rolls with fewer than{" "}
        {c?.roll_dte ?? 15} days left and sells when the averages cross back or the close falls {c?.trail_atr ?? 3}× daily
        volatility below its best. Expect a handful of trades a year, held for weeks; the backtest (29 trades, 2022–26)
        was positive but not statistically proven.
        {c && !c.enabled && <span className="ml-2 text-destructive">The desk is switched off in config.</span>}
        {evaluate.error && <span className="ml-2 text-destructive">{evaluate.error.message}</span>}
      </p>

      <StatStrip>
        <Stat label="Equity" value={b ? rupees(b.equity) : "—"} sub={b ? <>notional {rupees(b.capital)}</> : ""} />
        <Stat label="Realised" value={<Pnl value={b?.realised ?? 0} />} sub={b ? <>charges {rupees(b.charges)}</> : ""} />
        <Stat label="Open P&L" value={<Pnl value={b?.unrealised ?? 0} />} sub={b ? <>{b.open.length} open · next stake {rupees(b.stake)}</> : ""} />
        <Stat label="Trades" value={b ? String(b.trades) : "—"} sub={b && b.trades ? `${Math.round((b.wins / b.trades) * 100)}% winners` : "none closed yet"} />
      </StatStrip>

      <div className="mt-8"><SectionTitle>{`Trend at the last close${lastGood ? ` (${lastGood.trade_date})` : ""}`}</SectionTitle></div>
      {!lastGood ? (
        <Quiet>Not read yet. The first reading happens after today's close, or use the button above.</Quiet>
      ) : (
        <table className="w-full text-sm">
          <thead className={HEAD}>
            <tr><th className={TH}>Index</th><th className={TH}>Close</th><th className={TH}>Fast / slow avg</th>
              <th className={TH}>Daily vol</th><th className={TH}>Trailing stop</th><th className={TH}>Verdict</th></tr>
          </thead>
          <tbody>{Object.values(lastGood.states).map((s) => <StateRow key={s.symbol} s={s} />)}</tbody>
        </table>
      )}

      <div className="mt-8"><SectionTitle>Open positions</SectionTitle></div>
      {!b?.open.length ? (
        <Quiet>No open positions.</Quiet>
      ) : (
        <table className="w-full text-sm">
          <thead className={HEAD}>
            <tr><th className={TH}>Contract</th><th className={TH}>Qty</th><th className={TH}>Entry</th><th className={TH}>Last</th>
              <th className={TH}>P&L</th><th className={TH}>Signal</th></tr>
          </thead>
          <tbody>
            {b.open.map((p) => (
              <tr key={p.id} className={ROW}>
                <td className="py-2 font-mono">{p.option_symbol}</td>
                <td>{p.lots} × {p.lot}</td>
                <td className="font-mono">{price(p.entry_price)}</td>
                <td className="font-mono">{price(p.last_price ?? p.entry_price)}</td>
                <td><Pnl value={((p.last_price ?? p.entry_price) - p.entry_price) * p.qty} /></td>
                <td className="font-mono">{p.signal_date}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-8"><SectionTitle>Signals</SectionTitle></div>
      {!signals.data?.length ? (
        <Quiet>No signals yet. The trend turns a few times a year per index.</Quiet>
      ) : (
        <table className="w-full text-sm">
          <thead className={HEAD}>
            <tr><th className={TH}>Close of</th><th className={TH}>Index</th><th className={TH}>Action</th><th className={TH}>Why</th>
              <th className={TH}>Status</th></tr>
          </thead>
          <tbody>
            {signals.data.map((s) => (
              <tr key={s.id} className={ROW}>
                <td className="py-2 font-mono">{s.trade_date}</td>
                <td>{s.symbol} <span className="font-mono text-muted-foreground">{num(s.close)}</span></td>
                <td className={s.action === "enter" ? "text-pnl-up" : "text-pnl-down"}>{s.action === "enter" ? "buy call" : "sell"}</td>
                <td className="text-muted-foreground">{s.reason}</td>
                <td className={SIGNAL_STATUS[s.status]}>
                  {s.status}{s.status_reason && <span className="ml-1 text-xs text-muted-foreground">· <PrivateText text={s.status_reason} /></span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-8"><SectionTitle>Closed legs</SectionTitle></div>
      {!b?.closed.length ? (
        <Quiet>No closed legs yet. A roll closes one leg and opens the next under the same trade.</Quiet>
      ) : (
        <table className="w-full text-sm">
          <thead className={HEAD}>
            <tr><th className={TH}>Contract</th><th className={TH}>Qty</th><th className={TH}>Entry</th><th className={TH}>Exit</th>
              <th className={TH}>Net</th><th className={TH}>Why</th><th className={TH}>Closed</th></tr>
          </thead>
          <tbody>
            {b.closed.map((p) => (
              <tr key={p.id} className={ROW}>
                <td className="py-2 font-mono">{p.option_symbol}</td>
                <td>{p.qty}</td>
                <td className="font-mono">{price(p.entry_price)}</td>
                <td className="font-mono">{price(p.exit_price ?? 0)}</td>
                <td><Pnl value={p.net_pnl ?? 0} /></td>
                <td className="text-muted-foreground">{p.exit_reason}</td>
                <td className="text-muted-foreground">{p.exit_at ? timeAgo(p.exit_at) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-8"><SectionTitle>Daily readings</SectionTitle></div>
      {!runs.data?.length ? (
        <Quiet>No readings yet.</Quiet>
      ) : (
        <ul className="text-sm">
          {runs.data.slice(0, 10).map((r) => (
            <li key={r.id} className={cn(ROW, "flex gap-4 py-2")}>
              <span className="font-mono">{r.trade_date}</span>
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
