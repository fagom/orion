import { Link } from "react-router-dom";

import { type DecisionRow, type DecisionStatus, type Position, useConfigList } from "@/api/client";
import { cn, whenShort } from "@/lib/utils";

import { Private } from "./Private";

const STATUS: Record<string, { label: string; token: string }> = {
  reviewing: { label: "Reviewing", token: "--status-trade-proposed" },
  proposed: { label: "Proposed", token: "--status-trade-proposed" },
  filled: { label: "Filled", token: "--status-trade-filled" },
  vetoed: { label: "Vetoed", token: "--status-trade-vetoed" },
  blocked: { label: "Blocked", token: "--status-trade-reduced" },
  error: { label: "Error", token: "--status-trade-stopped" },
  expired: { label: "Expired", token: "--status-trade-squared_off" },
  target: { label: "Target", token: "--status-trade-target" },
  stop: { label: "Stopped", token: "--status-trade-stopped" },
  square_off: { label: "Squared off", token: "--status-trade-squared_off" },
  partial: { label: "Part booked", token: "--status-trade-target" },
  breakeven: { label: "Breakeven", token: "--status-trade-squared_off" },
  trail: { label: "Trailed out", token: "--status-trade-filled" },
  time: { label: "Time stop", token: "--status-trade-squared_off" },
  signal: { label: "Trend over", token: "--status-trade-squared_off" },
  open: { label: "Open", token: "--status-trade-approved" },
};

const SETUP_LABEL: Record<string, string> = { donchian55: "Donchian 55", ema20_50: "EMA 20/50" };
/** A setup key as people read it (crypto rules have their own names). */
export const setupLabel = (setup: string) => SETUP_LABEL[setup] ?? setup.replaceAll("_", " ");
/** Where a desk's page lives: the crypto desk has its own. */
export const deskHref = (deskKey: string) => (deskKey === "crypto" ? "/crypto" : `/desks/${deskKey}`);

/** One status vocabulary everywhere: a dot + label, never colour alone. */
export function StatusBadge({ status }: { status: DecisionStatus | string }) {
  const s = STATUS[status] ?? { label: status, token: "--status-trade-proposed" };
  return (
    <span className="inline-flex items-center gap-1.5 text-xs">
      <span className="size-1.5 rounded-full" style={{ background: `var(${s.token})` }} />
      {s.label}
    </span>
  );
}

const inr2 = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function Pnl({ value, className }: { value: number | null | undefined; className?: string }) {
  if (value == null) return <span className={cn("font-mono text-muted-foreground", className)}>—</span>;
  return (
    <span className={cn("font-mono", value > 0 && "text-pnl-up", value < 0 && "text-pnl-down", className)}>
      <Private>
        {value > 0 ? "+" : ""}
        {inr2.format(value)}
      </Private>
    </span>
  );
}

export const price = (n: number | null | undefined) => (n == null ? "—" : inr2.format(n));

/** Shares for equity, lots for futures and options. */
export function qtyLabel(qty: number, instrument?: string) {
  if (instrument === "futures" || instrument === "options") return `${qty} ${qty === 1 ? "lot" : "lots"}`;
  return String(qty);
}

export function Side({ side }: { side: string }) {
  return <span className={cn("font-mono text-xs", side === "BUY" ? "text-pnl-up" : "text-pnl-down")}>{side}</span>;
}

/** Phones: one tappable card per row instead of a wide table. */
function MobileRow({ to, title, side, meta, status, pnl, right }: {
  to?: string; title: string; side: string; meta: React.ReactNode; status: string; pnl: number | null | undefined;
  right?: React.ReactNode;
}) {
  const body = (
    <div className="flex items-start gap-3 py-2.5">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate font-mono text-sm">{title}</span>
          <Side side={side} />
          {right}
        </div>
        <div className="mt-0.5 truncate text-xs text-muted-foreground">{meta}</div>
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1">
        <Pnl value={pnl} />
        <StatusBadge status={status} />
      </div>
    </div>
  );
  return <li>{to ? <Link to={to} className="block active:bg-accent/40">{body}</Link> : body}</li>;
}

export function DecisionTable({ rows, compact = false }: { rows: DecisionRow[]; compact?: boolean }) {
  return (
    <>
    <ul className="divide-y divide-border md:hidden">
      {rows.map((d) => (
        <MobileRow
          key={d.id}
          to={`/decisions/${d.id}`}
          title={d.symbol}
          side={d.side}
          meta={<>
            {compact ? whenShort(d.created_at) : new Date(d.created_at).toLocaleString("en-IN", { hour12: false, day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}
            {" · "}{setupLabel(d.setup)}{d.exchange === "CRYPTO" ? " · crypto rule" : ` · score ${d.score.toFixed(0)}`}
            {!compact && <> · {qtyLabel(d.final_qty ?? d.proposed_qty, d.instrument)}</>}
          </>}
          status={d.status === "filled" && d.exit_reason ? d.exit_reason : d.status}
          pnl={d.net_pnl}
        />
      ))}
    </ul>
    <div className="table-scroll hidden md:block"><table className="w-full text-sm">
      <thead>
        <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
          <th className="py-2 font-medium">Time</th>
          <th className="font-medium">Symbol</th>
          <th className="font-medium">Side</th>
          <th className="font-medium">Setup</th>
          <th className="text-right font-medium">Score</th>
          {!compact && <th className="text-right font-medium">Qty</th>}
          <th className="pl-4 font-medium">Status</th>
          <th className="text-right font-medium">Net P&amp;L</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-border">
        {rows.map((d) => (
          <tr key={d.id} className="hover:bg-accent/40">
            <td className="py-2 font-mono text-xs text-muted-foreground">
              <Link to={`/decisions/${d.id}`} className="hover:text-foreground">
                {compact ? whenShort(d.created_at) : new Date(d.created_at).toLocaleString("en-IN", { hour12: false })}
              </Link>
            </td>
            <td>
              <Link to={`/decisions/${d.id}`} className="font-mono hover:underline">
                {d.symbol}
              </Link>
            </td>
            <td>
              <Side side={d.side} />
            </td>
            <td className="text-xs text-muted-foreground">{setupLabel(d.setup)}</td>
            <td className="text-right font-mono">{d.exchange === "CRYPTO" ? <span className="text-xs text-muted-foreground">rule</span> : d.score.toFixed(1)}</td>
            {!compact && <td className="text-right font-mono">{qtyLabel(d.final_qty ?? d.proposed_qty, d.instrument)}</td>}
            <td className="pl-4">
              <StatusBadge status={d.status === "filled" && d.exit_reason ? d.exit_reason : d.status} />
            </td>
            <td className="text-right">
              <Pnl value={d.net_pnl} />
            </td>
          </tr>
        ))}
      </tbody>
    </table></div>
    </>
  );
}

type ExitCfg = { breakeven_at_r?: number | null; trail_start_r?: number | null; trail_r?: number | null };

/** Where an open position's stop stands (initial, breakeven or trailing), how far the trade has run in R,
 * and the price that will move the stop next. */
export function stopPlan(p: Position, desk: ExitCfg | undefined): { state: string; detail: string } | null {
  if (p.exit_price != null) return null;
  const init = p.initial_stop ?? p.stop;
  const risk = Math.abs(p.entry_price - init);
  if (!risk) return null;
  const dir = p.side === "BUY" ? 1 : -1;
  const best = p.best_price ?? p.entry_price;
  const mfe = (dir * (best - p.entry_price)) / risk;
  const at = (r: number) => price(p.entry_price + dir * r * risk);
  const ran = `best ${mfe >= 0 ? "+" : ""}${mfe.toFixed(2)}R`;
  const moved = dir * (p.stop - init) > 1e-6;
  const atEntry = Math.abs(p.stop - p.entry_price) < 1e-6;
  const state = !moved ? "initial" : atEntry ? "breakeven" : "trailing";
  const be = desk?.breakeven_at_r, ts = desk?.trail_start_r, tr = desk?.trail_r;
  const next: string[] = [];
  if (state === "initial" && be) next.push(`breakeven at ${at(be)} (${be}R)`);
  if (state !== "trailing" && ts) next.push(`trails ${tr ?? 1}R behind best from ${at(ts)} (${ts}R)`);
  if (state === "trailing" && tr) next.push(`${tr}R behind best ${price(best)}`);
  if (!be && !ts) next.push("no trailing set on this desk");
  return { state, detail: [ran, ...next].join(" · ") };
}

export function PositionTable({ rows }: { rows: Position[] }) {
  const desks = useConfigList<ExitCfg>("desk");
  const deskOf = (p: Position) => desks.data?.find((d) => d.key === p.desk_key)?.data;
  const pnlOf = (p: Position) => {
    const last = p.exit_price ?? p.last_price ?? p.entry_price;
    return p.net_pnl ?? (p.side === "BUY" ? 1 : -1) * (last - p.entry_price) * p.qty * (p.multiplier ?? 1);
  };
  return (
    <>
    <ul className="divide-y divide-border md:hidden">
      {rows.map((p) => (
        <MobileRow
          key={p.id}
          to={p.decision_id ? `/decisions/${p.decision_id}` : undefined}
          title={p.symbol}
          side={p.side}
          right={<span className="font-mono text-xs text-muted-foreground">{qtyLabel(p.qty, p.instrument)}</span>}
          meta={<>
            {new Date(p.opened_at).toLocaleTimeString("en-IN", { hour12: false, hour: "2-digit", minute: "2-digit" })}
            {" · "}{price(p.entry_price)} → {price(p.exit_price ?? p.last_price ?? p.entry_price)}
            {" · "}SL {price(p.stop)} · T {price(p.target)}
            {(() => { const sp = stopPlan(p, deskOf(p)); return sp && <span className="block">SL {sp.state} · {sp.detail}</span>; })()}
          </>}
          status={p.exit_reason ?? "open"}
          pnl={pnlOf(p)}
        />
      ))}
    </ul>
    <div className="table-scroll hidden md:block"><table className="w-full text-sm">
      <thead>
        <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
          <th className="py-2 font-medium">Opened</th>
          <th className="font-medium">Symbol</th>
          <th className="font-medium">Side</th>
          <th className="text-right font-medium">Qty</th>
          <th className="text-right font-medium">Entry</th>
          <th className="text-right font-medium">Stop</th>
          <th className="text-right font-medium">Target</th>
          <th className="text-right font-medium">Last / Exit</th>
          <th className="pl-4 font-medium">Status</th>
          <th className="text-right font-medium">P&amp;L</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-border">
        {rows.map((p) => {
          const last = p.exit_price ?? p.last_price ?? p.entry_price;
          const sign = p.side === "BUY" ? 1 : -1;
          const pnl = p.net_pnl ?? sign * (last - p.entry_price) * p.qty * (p.multiplier ?? 1);
          return (
            <tr key={p.id} className="hover:bg-accent/40">
              <td className="py-2 font-mono text-xs text-muted-foreground">
                {new Date(p.opened_at).toLocaleTimeString("en-IN", { hour12: false, hour: "2-digit", minute: "2-digit" })}
              </td>
              <td>
                {p.decision_id ? (
                  <Link to={`/decisions/${p.decision_id}`} className="font-mono hover:underline">
                    {p.symbol}
                  </Link>
                ) : (
                  <span className="font-mono">{p.symbol}</span>
                )}
              </td>
              <td>
                <Side side={p.side} />
              </td>
              <td className="text-right font-mono">{qtyLabel(p.qty, p.instrument)}</td>
              <td className="text-right font-mono">{price(p.entry_price)}</td>
              <td className="text-right font-mono text-muted-foreground">
                {price(p.stop)}
                {(() => {
                  const sp = stopPlan(p, deskOf(p));
                  return sp && (
                    <span className="block text-[10px] whitespace-nowrap" title={sp.detail}>
                      <span className={cn(sp.state === "trailing" ? "text-pnl-up" : sp.state === "breakeven" && "text-foreground")}>
                        {sp.state}
                      </span>{" · "}{sp.detail.split(" · ")[0]}
                      {sp.detail.split(" · ")[1] && <span className="block">{sp.detail.split(" · ")[1]}</span>}
                    </span>
                  );
                })()}
              </td>
              <td className="text-right font-mono text-muted-foreground">{price(p.target)}</td>
              <td className="text-right font-mono">{price(last)}</td>
              <td className="pl-4">
                <StatusBadge status={p.exit_reason ?? "open"} />
              </td>
              <td className="text-right">
                <Pnl value={pnl} />
              </td>
            </tr>
          );
        })}
      </tbody>
    </table></div>
    </>
  );
}
