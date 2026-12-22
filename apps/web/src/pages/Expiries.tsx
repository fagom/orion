import { ChevronLeft, ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";

import { type ExpiryRow, useExpiries } from "@/api/client";
import { Page, SectionTitle } from "@/components/layout/Layout";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const INDEX = new Set(["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX", "BANKEX"]);
/** Indices first, then MCX, then stocks, so the index contracts are not hidden behind a busy day's stocks. */
const rank = (r: ExpiryRow) => (INDEX.has(r.underlying) ? 0 : r.exchange === "MCX" ? 1 : 2);
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** Colour by market: indices, stocks and MCX commodities each get their own chip colour. */
function chipClass(r: ExpiryRow) {
  if (r.exchange === "MCX") return "bg-[var(--status-trade-reduced)]/15 text-[var(--status-trade-reduced)]";
  if (INDEX.has(r.underlying)) return "bg-emerald-500/15 text-emerald-400";
  return "bg-sky-500/15 text-sky-400";
}

function label(r: ExpiryRow) {
  return `${r.underlying} ${r.instrument === "fut" ? "FUT" : "OPT"}`;
}

export function ExpiriesPage() {
  const today = new Date();
  const [month, setMonth] = useState(new Date(today.getFullYear(), today.getMonth(), 1));
  const [exchange, setExchange] = useState<"ALL" | "NFO" | "BFO" | "MCX">("ALL");
  const [instrument, setInstrument] = useState<"ALL" | "fut" | "opt">("ALL");
  const [selected, setSelected] = useState<string | null>(null);

  const first = new Date(month.getFullYear(), month.getMonth(), 1);
  const last = new Date(month.getFullYear(), month.getMonth() + 1, 0);
  // Pad to whole weeks (Mon-first) so the grid is complete.
  const gridStart = new Date(first);
  gridStart.setDate(first.getDate() - ((first.getDay() + 6) % 7));
  const gridEnd = new Date(last);
  gridEnd.setDate(last.getDate() + (6 - ((last.getDay() + 6) % 7)));
  const days: Date[] = [];
  for (const d = new Date(gridStart); d <= gridEnd; d.setDate(d.getDate() + 1)) days.push(new Date(d));

  const { data, isLoading, error } = useExpiries(iso(gridStart), iso(gridEnd));

  const rows = useMemo(
    () => (data?.rows ?? []).filter((r) => (exchange === "ALL" || r.exchange === exchange) && (instrument === "ALL" || r.instrument === instrument)),
    [data, exchange, instrument],
  );

  const byDay = useMemo(() => {
    const m = new Map<string, ExpiryRow[]>();
    for (const r of rows) m.set(r.expiry, [...(m.get(r.expiry) ?? []), r]);
    for (const list of m.values()) list.sort((a, b) => rank(a) - rank(b) || a.underlying.localeCompare(b.underlying));
    return m;
  }, [rows]);

  const upcoming = useMemo(() => {
    const todayIso = iso(today);
    const seen = new Map<string, ExpiryRow[]>();
    for (const r of rows) if (r.expiry >= todayIso) seen.set(r.expiry, [...(seen.get(r.expiry) ?? []), r]);
    return [...seen.entries()].sort(([a], [b]) => a.localeCompare(b)).slice(0, 14);
  }, [rows]);

  const shown = selected ? byDay.get(selected) ?? [] : null;

  return (
    <Page title="Expiry calendar">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Button variant="outline" size="icon" aria-label="Previous month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}>
          <ChevronLeft className="size-4" />
        </Button>
        <span className="min-w-36 text-center font-medium">
          {month.toLocaleString("en-IN", { month: "long", year: "numeric" })}
        </span>
        <Button variant="outline" size="icon" aria-label="Next month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}>
          <ChevronRight className="size-4" />
        </Button>
        <Button variant="ghost" size="sm" onClick={() => setMonth(new Date(today.getFullYear(), today.getMonth(), 1))}>Today</Button>
        <div className="ml-auto flex gap-2 text-sm">
          <select aria-label="Exchange" className="rounded-md border border-border bg-background px-2 py-1" value={exchange} onChange={(e) => setExchange(e.target.value as typeof exchange)}>
            <option value="ALL">All exchanges</option>
            <option value="NFO">NFO (stocks, NSE indices)</option>
            <option value="BFO">BFO (SENSEX, BANKEX)</option>
            <option value="MCX">MCX (commodities)</option>
          </select>
          <select aria-label="Instrument" className="rounded-md border border-border bg-background px-2 py-1" value={instrument} onChange={(e) => setInstrument(e.target.value as typeof instrument)}>
            <option value="ALL">Futures and options</option>
            <option value="fut">Futures</option>
            <option value="opt">Options</option>
          </select>
        </div>
      </div>

      {error && <p className="text-sm text-destructive">Could not load expiries: {(error as Error).message}</p>}
      {isLoading && <p className="text-sm text-muted-foreground">Loading expiries…</p>}

      <div className="grid gap-6 lg:grid-cols-[1fr_300px]">
        <div>
          <div className="grid grid-cols-7 border-b border-border text-center font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
            {WEEKDAYS.map((w) => <div key={w} className="py-2">{w}</div>)}
          </div>
          <div className="grid grid-cols-7">
            {days.map((d) => {
              const key = iso(d);
              const list = byDay.get(key) ?? [];
              const inMonth = d.getMonth() === month.getMonth();
              const isToday = key === iso(today);
              const isSel = key === selected;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setSelected(isSel ? null : key)}
                  className={cn(
                    "min-h-24 border-b border-r border-border/60 p-1.5 text-left align-top",
                    !inMonth && "opacity-40",
                    isSel && "bg-accent",
                  )}
                >
                  <div className={cn("mb-1 text-xs", isToday ? "font-semibold text-emerald-400" : "text-muted-foreground")}>
                    {d.getDate()}
                  </div>
                  <div className="flex flex-col gap-0.5">
                    {list.slice(0, 3).map((r) => (
                      <span key={`${r.exchange}-${r.underlying}-${r.instrument}`} className={cn("truncate rounded px-1 text-[10px]", chipClass(r), r.kind === "monthly" && "font-semibold")}>
                        {label(r)}
                      </span>
                    ))}
                    {list.length > 3 && <span className="text-[10px] text-muted-foreground">+{list.length - 3} more</span>}
                  </div>
                </button>
              );
            })}
          </div>
          <p className="mt-3 text-xs text-muted-foreground">
            Bold chip = monthly expiry. Green = index, blue = stock, amber = MCX. Click a day for every contract expiring that day.
          </p>
        </div>

        <aside>
          <SectionTitle>{shown ? selected! : "Next expiries"}</SectionTitle>
          {(shown ?? []).length === 0 && shown && <p className="text-sm text-muted-foreground">Nothing expires this day.</p>}
          <ul className="flex flex-col gap-1 text-sm">
            {(shown ?? upcoming.flatMap(([day, list]) => list.map((r) => ({ day, r })))).map((item) => {
              const r = "r" in item ? item.r : item;
              const day = "r" in item ? item.day : r.expiry;
              return (
                <li key={`${day}-${r.exchange}-${r.underlying}-${r.instrument}`} className="flex items-center justify-between border-b border-border/60 py-1.5">
                  <span className="flex items-center gap-2">
                    <span className={cn("rounded px-1 text-[10px]", chipClass(r))}>{r.exchange}</span>
                    <span>{label(r)}</span>
                    {r.kind === "monthly" && <span className="text-[10px] text-muted-foreground">monthly</span>}
                  </span>
                  <span className="font-mono text-xs text-muted-foreground">
                    {shown ? `${r.days_to_expiry}d` : `${day.slice(5)} · ${r.days_to_expiry}d`}
                  </span>
                </li>
              );
            })}
          </ul>
          {data && <p className="mt-3 text-xs text-muted-foreground">As of {data.as_of}. Source: NSE F&O bhavcopy and OpenAlgo.</p>}
        </aside>
      </div>
    </Page>
  );
}
