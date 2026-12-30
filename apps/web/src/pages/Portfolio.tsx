import { ChevronRight, RefreshCw } from "lucide-react";
import { useState } from "react";

import {
  type LtOrder,
  useBrokerHoldings,
  useBrokerPositions,
  useConfig,
  useLtBook,
  useLtOrders,
  useLtRun,
  useLtRuns,
  useRebalanceNow,
} from "@/api/client";
import { Page, SectionTitle } from "@/components/layout/Layout";
import { ApprovalCard } from "@/components/trading/Approvals";
import { Pnl, price, Side } from "@/components/trading/bits";
import { Stat, StatStrip } from "@/components/trading/Stats";
import { Button } from "@/components/ui/button";
import { Private, PrivateText, rupees } from "@/components/trading/Private";
import { useAmountsHidden } from "@/lib/privacy";
import { cn, timeAgo } from "@/lib/utils";

const pct = (n: unknown) => (typeof n === "number" ? `${(n * 100).toFixed(1)}%` : "—");
const TH = "py-2 font-medium";
const HEAD = "border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase";

const ORDER_STATUS: Record<LtOrder["status"], string> = {
  pending_approval: "text-[var(--status-trade-reduced)]",
  approved: "text-[var(--status-trade-approved)]",
  filled: "text-pnl-up",
  rejected: "text-muted-foreground line-through",
  cancelled: "text-muted-foreground",
};

function Conviction({ n }: { n: number | null }) {
  if (!n) return <span className="text-muted-foreground">—</span>;
  return (
    <span className="inline-flex gap-0.5" aria-label={`Conviction ${n} of 5`}>
      {[1, 2, 3, 4, 5].map((i) => (
        <span key={i} className={cn("size-1.5 rounded-full", i <= n ? "bg-orion-accent" : "bg-muted")} />
      ))}
    </span>
  );
}

function Quiet({ children }: { children: React.ReactNode }) {
  return <p className="border-y border-border py-4 text-sm text-muted-foreground">{children}</p>;
}

export function PortfolioPage() {
  const hidden = useAmountsHidden();
  const book = useLtBook();
  const pending = useLtOrders("pending_approval");
  const runs = useLtRuns();
  const latest = runs.data?.[0];
  const run = useLtRun(latest?.id);
  const cfg = useConfig<{ rebalance_day: string; rebalance_time: string; max_holdings: number; enabled: boolean }>("longterm");
  const rebalance = useRebalanceNow();
  const b = book.data;
  const theses = new Map(run.data?.theses.map((t) => [t.symbol, t.thesis]));
  const running = latest?.status === "running" || rebalance.isPending;

  return (
    <Page
      title="Portfolio"
      actions={
        <Button size="sm" variant="outline" disabled={running} onClick={() => rebalance.mutate()}>
          <RefreshCw className={cn("size-3.5", running && "animate-spin")} /> {running ? "Rebalancing…" : "Rebalance now"}
        </Button>
      }
    >
      <p className="mb-6 text-sm text-muted-foreground">
        Orion's long-term (delivery) paper book. Every {cfg.data?.data.rebalance_day ?? "Friday"} at{" "}
        {cfg.data?.data.rebalance_time ?? "18:30"} the screen ranks the universe, the Equity Research agent writes theses
        for the shortlist, and the Portfolio Manager proposes changes within the limits. Larger orders wait for you below.
        {rebalance.error && <span className="ml-2 text-destructive">{rebalance.error.message}</span>}
      </p>

      <StatStrip>
        <Stat label="Book value" value={b ? rupees(b.book_value) : "—"} sub={b ? <>started with {rupees(b.capital)}</> : ""} />
        <Stat label="P&L" value={<Pnl value={b?.pnl ?? 0} />} sub={b ? <>{b.pnl_pct.toFixed(2)}% · charges {rupees(b.charges)}</> : ""} />
        <Stat label="Invested" value={b ? rupees(b.value) : "—"} sub={b ? <>cost {rupees(b.invested)}</> : ""} />
        <Stat label="Cash" value={b ? rupees(b.cash) : "—"} sub={b && b.book_value ? `${((b.cash / b.book_value) * 100).toFixed(1)}% of the book` : ""} />
        <Stat label="Holdings" value={b?.holdings.length ?? 0} sub={`of ${cfg.data?.data.max_holdings ?? "—"} max`} />
      </StatStrip>

      {pending.data && pending.data.length > 0 && (
        <div className="mt-10">
          <SectionTitle>{`Waiting for your approval (${pending.data.length})`}</SectionTitle>
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            {pending.data.map((o) => (
              <ApprovalCard key={o.id} o={o} thesis={theses.get(o.symbol)} />
            ))}
          </div>
        </div>
      )}

      <div className="mt-10">
        <SectionTitle>Holdings</SectionTitle>
        {b?.holdings.length ? (
          <div className="table-scroll"><table className="w-full text-sm">
            <thead>
              <tr className={HEAD}>
                <th className={TH}>Symbol</th>
                <th className={TH}>Sector</th>
                <th className={cn(TH, "text-right")}>Qty</th>
                <th className={cn(TH, "text-right")}>Avg cost</th>
                <th className={cn(TH, "text-right")}>Last</th>
                <th className={cn(TH, "text-right")}>Value</th>
                <th className={cn(TH, "text-right")}>Weight</th>
                <th className={cn(TH, "text-right")}>P&amp;L</th>
                <th className={cn(TH, "pl-6")}>Conviction</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {b.holdings.map((h) => (
                <tr key={h.symbol} title={hidden ? undefined : h.thesis ?? undefined}>
                  <td className="py-2 font-mono">{h.symbol}</td>
                  <td className="text-xs text-muted-foreground">{h.sector.startsWith("other:") ? "—" : h.sector}</td>
                  <td className="text-right font-mono tabular-nums">{h.qty}</td>
                  <td className="text-right font-mono tabular-nums">{price(h.avg_cost)}</td>
                  <td className="text-right font-mono tabular-nums">{price(h.last_price)}</td>
                  <td className="text-right font-mono tabular-nums">{rupees(h.value)}</td>
                  <td className="text-right font-mono tabular-nums">{h.weight_pct.toFixed(1)}%</td>
                  <td className="text-right"><Pnl value={h.pnl} /> <span className="text-xs text-muted-foreground">{h.pnl_pct.toFixed(1)}%</span></td>
                  <td className="pl-6"><Conviction n={h.conviction} /></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        ) : (
          <Quiet>
            No holdings yet.{" "}
            {latest ? "Approved orders fill at the next market open." : "The first rebalance builds the book; run it now with “Rebalance now”."}
          </Quiet>
        )}
      </div>

      <LatestRun />
      <BrokerAccount />
    </Page>
  );
}

function LatestRun() {
  const hidden = useAmountsHidden();
  const runs = useLtRuns();
  const latest = runs.data?.[0];
  const run = useLtRun(latest?.id);
  const [showAll, setShowAll] = useState(false);
  if (!latest) return null;
  const r = run.data;
  const screen = r?.screen ?? [];
  const shown = showAll ? screen : screen.filter((s) => s.rank !== null).slice(0, 12);

  return (
    <div className="mt-10">
      <SectionTitle>Latest rebalance</SectionTitle>
      <p className="mb-3 text-xs text-muted-foreground">
        {new Date(latest.started_at).toLocaleString("en-IN", { hour12: false })} · {latest.trigger} ·{" "}
        {latest.status === "running" ? "running…" : latest.status} · {latest.screened} screened · {latest.shortlisted} researched ·{" "}
        {latest.orders} orders · {latest.mode === "agents" ? "agents" : "equal weight (no agents)"}
      </p>
      {latest.error && <p className="mb-3 text-sm text-destructive">{latest.error}</p>}
      {r?.pm_summary && (
        <div className="mb-6 max-w-4xl border-l-2 border-orion-accent bg-orion-accent/5 px-3 py-2 text-sm whitespace-pre-line">
          {r.pm_summary}
        </div>
      )}

      {r && r.orders.length > 0 && (
        <div className="table-scroll"><table className="mb-8 w-full text-sm">
          <thead>
            <tr className={HEAD}>
              <th className={TH}>Order</th>
              <th className={TH}>Symbol</th>
              <th className={cn(TH, "text-right")}>Qty</th>
              <th className={cn(TH, "text-right")}>Est. value</th>
              <th className={cn(TH, "text-right")}>Target</th>
              <th className={cn(TH, "pl-6")}>Reason</th>
              <th className={TH}>Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {r.orders.map((o) => (
              <tr key={o.id}>
                <td className="py-2"><Side side={o.side} /> <span className="text-xs text-muted-foreground">{o.action}</span></td>
                <td className="font-mono">{o.symbol}</td>
                <td className="text-right font-mono tabular-nums">{o.qty}</td>
                <td className="text-right font-mono tabular-nums">{rupees(o.notional)}</td>
                <td className="text-right font-mono tabular-nums">{o.target_weight_pct ?? "—"}%</td>
                <td className="max-w-md truncate pl-6 text-xs text-muted-foreground" title={hidden ? undefined : o.reason}><PrivateText text={o.reason} /></td>
                <td className={cn("text-xs", ORDER_STATUS[o.status])}>
                  {o.status.replace("_", " ")}{o.status === "filled" && o.fill_price ? ` @ ${price(o.fill_price)}` : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table></div>
      )}

      {r && r.theses.length > 0 && (
        <div className="mb-8 grid grid-cols-1 gap-3 xl:grid-cols-2">
          {r.theses.map((t) => (
            <details key={t.symbol} className="group rounded-md border border-border p-4 text-sm">
              <summary className="flex cursor-pointer list-none items-center gap-3">
                <ChevronRight className="size-3.5 text-muted-foreground transition-transform group-open:rotate-90" />
                <span className="font-mono">{t.symbol}</span>
                <Conviction n={t.conviction} />
                <span className="line-clamp-1 flex-1 text-xs text-muted-foreground"><PrivateText text={t.thesis} /></span>
              </summary>
              <p className="mt-3 leading-relaxed"><PrivateText text={t.thesis} /></p>
              <p className="mt-2 text-xs text-muted-foreground">Risks: <PrivateText text={t.risks.join("; ")} /></p>
              <p className="mt-1 text-xs text-muted-foreground">Exit if: {t.invalidation}</p>
            </details>
          ))}
        </div>
      )}

      {screen.length > 0 && (
        <>
          <div className="table-scroll"><table className="w-full text-sm">
            <thead>
              <tr className={HEAD}>
                <th className={TH}>Rank</th>
                <th className={TH}>Symbol</th>
                <th className={cn(TH, "text-right")}>Score</th>
                <th className={cn(TH, "text-right")}>12m vs index</th>
                <th className={cn(TH, "text-right")}>6m vs index</th>
                <th className={cn(TH, "text-right")}>Volatility</th>
                <th className={cn(TH, "text-right")}>Max drawdown</th>
                <th className={cn(TH, "text-right")}>From 52w high</th>
                <th className={cn(TH, "pl-6")}>Note</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {shown.map((s) => (
                <tr key={s.symbol} className={cn(!s.eligible && "text-muted-foreground")}>
                  <td className="py-2 font-mono tabular-nums">{s.rank ?? "—"}</td>
                  <td className="font-mono">{s.symbol}{s.shortlisted && <span className="ml-2 text-[10px] text-orion-accent">researched</span>}</td>
                  <td className="text-right font-mono tabular-nums">{s.score ?? "—"}</td>
                  <td className="text-right font-mono tabular-nums">{pct(s.metrics.rs_12m)}</td>
                  <td className="text-right font-mono tabular-nums">{pct(s.metrics.rs_6m)}</td>
                  <td className="text-right font-mono tabular-nums">{pct(s.metrics.vol_annual)}</td>
                  <td className="text-right font-mono tabular-nums">{pct(s.metrics.max_drawdown_1y)}</td>
                  <td className="text-right font-mono tabular-nums">{pct(s.metrics.from_52w_high)}</td>
                  <td className="pl-6 text-xs">{s.eligible ? "" : String(s.metrics.reason ?? "")}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
          <button type="button" className="mt-2 text-xs text-muted-foreground hover:text-foreground" onClick={() => setShowAll((v) => !v)}>
            {showAll ? "Show the top 12" : `Show all ${screen.length} screened (including ineligible)`}
          </button>
        </>
      )}
    </div>
  );
}

function BrokerAccount() {
  const holdings = useBrokerHoldings();
  const positions = useBrokerPositions();
  const open = (positions.data ?? []).filter((p) => Number(p.quantity) !== 0 || Number(p.pnl) !== 0);
  const stats = holdings.data?.statistics ?? {};
  return (
    <div className="mt-12">
      <SectionTitle>Real broker account (read-only)</SectionTitle>
      <p className="mb-3 text-xs text-muted-foreground">
        From OpenAlgo. Orion never places orders; these are your own holdings and trades. The account guard watches their P&amp;L.
      </p>
      {holdings.isError ? (
        <Quiet>Broker unreachable: {holdings.error.message}</Quiet>
      ) : holdings.data?.holdings.length ? (
        <div className="table-scroll"><table className="mb-6 w-full text-sm">
          <thead>
            <tr className={HEAD}>
              <th className={TH}>Holding</th>
              <th className={cn(TH, "text-right")}>Qty</th>
              <th className={cn(TH, "text-right")}>P&amp;L</th>
              <th className={cn(TH, "text-right")}>P&amp;L %</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {holdings.data.holdings.map((h) => (
              <tr key={`${h.exchange}:${h.symbol}`}>
                <td className="py-2 font-mono">{h.symbol}</td>
                <td className="text-right font-mono"><Private>{h.quantity}</Private></td>
                <td className="text-right"><Pnl value={h.pnl} /></td>
                <td className="text-right font-mono">{h.pnlpercent?.toFixed(2)}%</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="text-xs text-muted-foreground">
              <td className="py-2">Total value {rupees(stats.totalholdingvalue ?? 0)}</td>
              <td colSpan={3} className="text-right"><Pnl value={stats.totalprofitandloss ?? 0} /></td>
            </tr>
          </tfoot>
        </table></div>
      ) : (
        <p className="mb-4 text-sm text-muted-foreground">{holdings.isLoading ? "Loading…" : "No holdings in the account."}</p>
      )}
      {open.length > 0 && (
        <div className="table-scroll"><table className="w-full text-sm">
          <thead>
            <tr className={HEAD}>
              <th className={TH}>Position today</th>
              <th className={TH}>Product</th>
              <th className={cn(TH, "text-right")}>Qty</th>
              <th className={cn(TH, "text-right")}>Avg</th>
              <th className={cn(TH, "text-right")}>LTP</th>
              <th className={cn(TH, "text-right")}>P&amp;L</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {open.map((p) => (
              <tr key={`${p.exchange}:${p.symbol}:${p.product}`}>
                <td className="py-2 font-mono">{p.symbol}</td>
                <td className="text-xs text-muted-foreground">{p.product}</td>
                <td className="text-right font-mono"><Private>{p.quantity}</Private></td>
                <td className="text-right font-mono">{price(Number(p.average_price))}</td>
                <td className="text-right font-mono">{price(Number(p.ltp))}</td>
                <td className="text-right"><Pnl value={Number(p.pnl)} /></td>
              </tr>
            ))}
          </tbody>
        </table></div>
      )}
      <p className="mt-2 text-[11px] text-muted-foreground">Updated {holdings.dataUpdatedAt ? timeAgo(new Date(holdings.dataUpdatedAt).toISOString()) : "—"}</p>
    </div>
  );
}
