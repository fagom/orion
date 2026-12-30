import { RefreshCw } from "lucide-react";

import { type SwSignal, useConfig, useSwBook, useSwRuns, useSwScanNow, useSwSignals } from "@/api/client";
import { Page, SectionTitle } from "@/components/layout/Layout";
import { Pnl, price } from "@/components/trading/bits";
import { Stat, StatStrip } from "@/components/trading/Stats";
import { Button } from "@/components/ui/button";
import { PrivateText, rupees } from "@/components/trading/Private";
import { useAmountsHidden } from "@/lib/privacy";
import { cn, timeAgo } from "@/lib/utils";

const TH = "py-2 font-medium";
const HEAD = "border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase";
const ROW = "border-b border-border/60";

const SIGNAL_STATUS: Record<SwSignal["status"], string> = {
  pending: "text-[var(--status-trade-reduced)]",
  filled: "text-pnl-up",
  skipped: "text-muted-foreground",
  expired: "text-muted-foreground line-through",
};

function Quiet({ children }: { children: React.ReactNode }) {
  return <p className="border-y border-border py-4 text-sm text-muted-foreground">{children}</p>;
}

export function SwingPage() {
  const hidden = useAmountsHidden();
  const book = useSwBook();
  const signals = useSwSignals();
  const runs = useSwRuns();
  const scan = useSwScanNow();
  const cfg = useConfig<{ enabled: boolean; scan_time: string; entry_time: string; exit_time: string; hold_sessions: number;
    max_positions: number; stake_inr: number; min_abs_z: number }>("swing");
  const c = cfg.data?.data;
  const b = book.data;
  const latest = runs.data?.[0];
  const running = latest?.status === "running" || scan.isPending;

  return (
    <Page
      title="Post-results"
      actions={
        <Button size="sm" variant="outline" disabled={running} onClick={() => scan.mutate()}>
          <RefreshCw className={cn("size-3.5", running && "animate-spin")} /> {running ? "Scanning…" : "Scan today"}
        </Button>
      }
    >
      <p className="mb-6 text-sm text-muted-foreground">
        A paper swing book in stock options. Every trading evening from {c?.scan_time ?? "19:00"} Orion reads NSE's F&O
        bhavcopy and looks for stocks whose option IV just collapsed after results with a reaction of at least{" "}
        {c?.min_abs_z ?? 1}σ. It buys the ATM monthly call (up) or put (down) at {c?.entry_time ?? "09:20"} next morning,
        up to {c?.max_positions ?? 2} positions of {rupees(c?.stake_inr ?? 45_000)}, and sells at {c?.exit_time ?? "15:20"}{" "}
        on the {c?.hold_sessions ?? 5}th session. Expect many small losses and a few large winners.
        {c && !c.enabled && <span className="ml-2 text-destructive">The desk is switched off in config.</span>}
        {scan.error && <span className="ml-2 text-destructive">{scan.error.message}</span>}
      </p>

      <StatStrip>
        <Stat label="Equity" value={b ? rupees(b.equity) : "—"} sub={b ? <>started with {rupees(b.capital)}</> : ""} />
        <Stat label="Realised" value={<Pnl value={b?.realised ?? 0} />} sub={b ? <>charges {rupees(b.charges)}</> : ""} />
        <Stat label="Open P&L" value={<Pnl value={b?.unrealised ?? 0} />} sub={b ? <>{b.open.length} open · cash {rupees(b.cash)}</> : ""} />
        <Stat label="Trades" value={b ? String(b.trades) : "—"} sub={b && b.trades ? `${Math.round((b.wins / b.trades) * 100)}% winners` : "none closed yet"} />
      </StatStrip>

      <div className="mt-8"><SectionTitle>Open positions</SectionTitle></div>
      {!b?.open.length ? (
        <Quiet>No open positions.</Quiet>
      ) : (
        <table className="w-full text-sm">
          <thead className={HEAD}>
            <tr><th className={TH}>Contract</th><th className={TH}>Qty</th><th className={TH}>Entry</th><th className={TH}>Last</th>
              <th className={TH}>P&L</th><th className={TH}>Exit on</th></tr>
          </thead>
          <tbody>
            {b.open.map((p) => (
              <tr key={p.id} className={ROW}>
                <td className="py-2 font-mono">{p.option_symbol}</td>
                <td>{p.lots} × {p.lot}</td>
                <td className="font-mono">{price(p.entry_price)}</td>
                <td className="font-mono">{price(p.last_price ?? p.entry_price)}</td>
                <td><Pnl value={((p.last_price ?? p.entry_price) - p.entry_price) * p.qty} /></td>
                <td className="font-mono">{p.exit_due}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-8"><SectionTitle>Signals</SectionTitle></div>
      {!signals.data?.length ? (
        <Quiet>No signals yet. They cluster in results seasons (mid-January to mid-February, and the same months each quarter).</Quiet>
      ) : (
        <table className="w-full text-sm">
          <thead className={HEAD}>
            <tr><th className={TH}>Day</th><th className={TH}>Stock</th><th className={TH}>Reaction</th><th className={TH}>IV</th>
              <th className={TH}>Contract</th><th className={TH}>Status</th></tr>
          </thead>
          <tbody>
            {signals.data.map((s) => (
              <tr key={s.id} className={ROW}>
                <td className="py-2 font-mono">{s.trade_date}</td>
                <td>{s.symbol}</td>
                <td className={cn("font-mono", s.z > 0 ? "text-pnl-up" : "text-pnl-down")}>{s.z > 0 ? "+" : ""}{s.z.toFixed(1)}σ</td>
                <td className="font-mono text-muted-foreground">
                  {s.iv_before && s.iv_after ? `${(s.iv_before * 100).toFixed(0)}% → ${(s.iv_after * 100).toFixed(0)}%` : "—"}
                </td>
                <td className="font-mono">{s.option_symbol} <span className="text-muted-foreground">@ {price(s.ref_price)}</span></td>
                <td className={SIGNAL_STATUS[s.status]} title={hidden ? undefined : s.status_reason ?? ""}>
                  {s.status}{s.status_reason && <span className="ml-1 text-xs text-muted-foreground">· <PrivateText text={s.status_reason} /></span>}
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
            <tr><th className={TH}>Contract</th><th className={TH}>Qty</th><th className={TH}>Entry</th><th className={TH}>Exit</th>
              <th className={TH}>Net</th><th className={TH}>Closed</th></tr>
          </thead>
          <tbody>
            {b.closed.map((p) => (
              <tr key={p.id} className={ROW}>
                <td className="py-2 font-mono">{p.option_symbol}</td>
                <td>{p.qty}</td>
                <td className="font-mono">{price(p.entry_price)}</td>
                <td className="font-mono">{price(p.exit_price ?? 0)}</td>
                <td><Pnl value={p.net_pnl ?? 0} /></td>
                <td className="text-muted-foreground">{p.exit_at ? timeAgo(p.exit_at) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-8"><SectionTitle>Nightly scans</SectionTitle></div>
      {!runs.data?.length ? (
        <Quiet>No scans yet.</Quiet>
      ) : (
        <ul className="text-sm">
          {runs.data.slice(0, 10).map((r) => (
            <li key={r.id} className={cn(ROW, "flex gap-4 py-2")}>
              <span className="font-mono">{r.trade_date}</span>
              <span className={r.status === "failed" ? "text-destructive" : "text-muted-foreground"}>{r.status.replace("_", " ")}</span>
              <span>{r.signals} signals · {r.stocks} stocks</span>
              <span className="ml-auto text-muted-foreground"><PrivateText text={r.error ?? r.notes.at(-1)} /> · {timeAgo(r.started_at)}</span>
            </li>
          ))}
        </ul>
      )}
    </Page>
  );
}
