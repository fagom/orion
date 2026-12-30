import { ChevronRight, Lightbulb, NotebookPen } from "lucide-react";
import { Link } from "react-router-dom";

import { type JournalEntry, useJournal, useJournalStats, useRunJournal } from "@/api/client";
import { Page, SectionTitle } from "@/components/layout/Layout";
import { Pnl, price, qtyLabel, setupLabel, Side, StatusBadge } from "@/components/trading/bits";
import { Stat, StatStrip } from "@/components/trading/Stats";
import { Button } from "@/components/ui/button";
import { Private, PrivateText } from "@/components/trading/Private";
import { cn } from "@/lib/utils";

const GRADE: Record<string, string> = {
  good: "bg-pnl-up/15 text-pnl-up",
  acceptable: "bg-muted text-muted-foreground",
  poor: "bg-pnl-down/15 text-pnl-down",
};

function dayLabel(iso: string) {
  const d = new Date(iso);
  const today = new Date();
  const yest = new Date(today);
  yest.setDate(today.getDate() - 1);
  if (d.toDateString() === today.toDateString()) return "Today";
  if (d.toDateString() === yest.toDateString()) return "Yesterday";
  return d.toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
}

function held(e: JournalEntry) {
  const m = Math.round((new Date(e.closed_at).getTime() - new Date(e.opened_at).getTime()) / 60000);
  return m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${m}m`;
}

function Entry({ e }: { e: JournalEntry }) {
  return (
    <article className="py-5">
      <header className="flex items-center gap-3">
        <span className={cn("rounded px-1.5 py-0.5 font-mono text-[10px] uppercase", GRADE[e.grade])}>{e.grade}</span>
        {e.decision_id ? (
          <Link to={`/decisions/${e.decision_id}`} className="font-mono text-sm hover:underline">{e.symbol}</Link>
        ) : (
          <span className="font-mono text-sm">{e.symbol}</span>
        )}
        <Side side={e.side} />
        <span className="font-mono text-xs text-muted-foreground">
          {qtyLabel(e.qty, e.instrument)} · {price(e.entry_price)} → {price(e.exit_price)}
        </span>
        <span className="ml-auto flex items-center gap-4">
          <StatusBadge status={e.exit_reason} />
          <Pnl value={e.net_pnl} className="w-24 text-right" />
        </span>
      </header>
      <p className="mt-1 text-xs text-muted-foreground">
        {e.desk_key} · {e.setup?.replaceAll("_", " ") ?? "—"} · held {held(e)} · closed{" "}
        {new Date(e.closed_at).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false })}
      </p>

      <p className="mt-3 max-w-4xl text-sm leading-relaxed"><PrivateText text={e.summary} /></p>

      <div className="mt-3 flex max-w-4xl gap-2.5 border-l-2 border-orion-accent bg-orion-accent/5 px-3 py-2 text-sm">
        <Lightbulb className="mt-0.5 size-4 shrink-0 text-orion-accent" />
        <span><PrivateText text={e.lesson} /></span>
      </div>

      <details className="group mt-3 max-w-4xl text-sm">
        <summary className="flex cursor-pointer list-none items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
          <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" />
          Entry and exit timing
          {e.tags.length > 0 && (
            <span className="ml-3 flex gap-1.5">
              {e.tags.map((t) => (
                <span key={t} className="rounded bg-muted px-1.5 font-mono text-[10px]">{t}</span>
              ))}
            </span>
          )}
        </summary>
        <dl className="mt-2 grid grid-cols-1 gap-3 pl-5 md:grid-cols-2">
          <div>
            <dt className="text-xs text-muted-foreground">Entry</dt>
            <dd className="leading-relaxed">{e.entry_timing}</dd>
          </div>
          <div>
            <dt className="text-xs text-muted-foreground">Exit</dt>
            <dd className="leading-relaxed">{e.exit_timing}</dd>
          </div>
        </dl>
      </details>
    </article>
  );
}

export function JournalPage() {
  const stats = useJournalStats();
  const entries = useJournal();
  const run = useRunJournal();
  const rows = stats.data?.by_desk_setup ?? [];
  const pending = stats.data?.pending ?? 0;

  const trades = rows.reduce((n, r) => n + r.trades, 0);
  const wins = rows.reduce((n, r) => n + r.wins, 0);
  const net = rows.reduce((n, r) => n + r.net, 0);
  const charges = rows.reduce((n, r) => n + r.charges, 0);
  const journaled = rows.reduce((n, r) => n + r.journaled, 0);

  const byDay = new Map<string, JournalEntry[]>();
  for (const e of entries.data ?? []) {
    const k = new Date(e.closed_at).toDateString();
    byDay.set(k, [...(byDay.get(k) ?? []), e]);
  }

  return (
    <Page
      title="Journal"
      actions={
        <Button size="sm" variant="outline" disabled={run.isPending || pending === 0} onClick={() => run.mutate()}>
          <NotebookPen className="size-3.5" /> {run.isPending ? "Writing…" : pending ? `Write ${pending} pending` : "All written"}
        </Button>
      }
    >
      <p className="mb-6 text-sm text-muted-foreground">
        The Journal agent reviews every closed paper trade after each session (15:45 NSE, 23:45 MCX). Statistics come from
        the trades themselves.
        {run.data && (
          <span className="ml-2 text-foreground">
            {run.data.skipped_reason ? `Not written: ${run.data.skipped_reason}.` : `Wrote ${run.data.written}.`}
          </span>
        )}
      </p>

      <StatStrip>
        <Stat label="Closed trades" value={trades} sub={<><Private>{charges ? price(charges) : "0"}</Private> in charges</>} />
        <Stat label="Win rate" value={trades ? `${Math.round((wins / trades) * 100)}%` : "—"} sub={`${wins} of ${trades}`} />
        <Stat label="Expectancy" value={<Pnl value={trades ? net / trades : null} />} sub="net per trade" />
        <Stat label="Net P&L" value={<Pnl value={net} />} sub="all closed paper trades" />
        <Stat label="Post-mortems" value={journaled} sub={pending ? `${pending} pending` : "up to date"} />
      </StatStrip>

      {rows.length > 0 && (
        <div className="mt-10">
          <SectionTitle>By desk and setup</SectionTitle>
          <div className="table-scroll"><table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
                <th className="py-2 font-medium">Desk</th>
                <th className="font-medium">Setup</th>
                <th className="text-right font-medium">Trades</th>
                <th className="text-right font-medium">Win rate</th>
                <th className="text-right font-medium">Avg win</th>
                <th className="text-right font-medium">Avg loss</th>
                <th className="text-right font-medium">Expectancy</th>
                <th className="text-right font-medium">Net</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((r) => (
                <tr key={`${r.desk_key}/${r.setup}`}>
                  <td className="py-2">{r.desk_key}</td>
                  <td className="text-muted-foreground">{setupLabel(r.setup)}</td>
                  <td className="text-right font-mono tabular-nums">{r.trades}</td>
                  <td className="text-right font-mono tabular-nums">{r.trades ? Math.round((r.wins / r.trades) * 100) : 0}%</td>
                  <td className="text-right">{r.wins ? <Pnl value={r.avg_win} /> : <span className="text-muted-foreground">—</span>}</td>
                  <td className="text-right">{r.trades - r.wins ? <Pnl value={r.avg_loss} /> : <span className="text-muted-foreground">—</span>}</td>
                  <td className="text-right"><Pnl value={r.expectancy} /></td>
                  <td className="text-right"><Pnl value={r.net} /></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        </div>
      )}

      <div className="mt-10">
        <SectionTitle>Post-mortems</SectionTitle>
        {byDay.size === 0 ? (
          <p className="border-y border-border py-4 text-sm text-muted-foreground">
            {pending
              ? `${pending} closed trades are waiting. They are written after the session closes, or now with the button above.`
              : "Post-mortems appear after the first closed paper trades."}
          </p>
        ) : (
          [...byDay.entries()].map(([day, list]) => (
            <section key={day}>
              <h3 className="mt-2 border-b border-border pb-2 text-xs font-medium text-muted-foreground">
                {dayLabel(list[0]!.closed_at)} · {list.length} {list.length === 1 ? "trade" : "trades"} ·{" "}
                <Pnl value={list.reduce((n, e) => n + e.net_pnl, 0)} />
              </h3>
              <div className="divide-y divide-border">
                {list.map((e) => (
                  <Entry key={e.id} e={e} />
                ))}
              </div>
            </section>
          ))
        )}
      </div>
    </Page>
  );
}
