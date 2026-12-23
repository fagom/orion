import { ChevronLeft, ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";

import { type ExpiryRow, useExpiries } from "@/api/client";
import { Page } from "@/components/layout/Layout";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const INDEX = new Set(["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX", "BANKEX"]);
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

type Scope = "all" | "indices" | "stocks" | "mcx";
const SCOPES: { key: Scope; label: string }[] = [
  { key: "all", label: "All" },
  { key: "indices", label: "Indices" },
  { key: "stocks", label: "Stocks" },
  { key: "mcx", label: "MCX" },
];

type Market = "indices" | "mcx" | "stocks";
const marketOf = (r: ExpiryRow): Market => (r.exchange === "MCX" ? "mcx" : INDEX.has(r.underlying) ? "indices" : "stocks");

/** One contract family per underlying on a given day: futures and options merged. */
type Family = { name: string; exchange: string; fut: boolean; opt: boolean; monthly: boolean; market: Market };
type DayGroup = { indices: Family[]; mcx: Family[]; stocks: Family[] };

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

function families(rows: ExpiryRow[]): DayGroup {
  const m = new Map<string, Family>();
  for (const r of rows) {
    const key = `${r.exchange}:${r.underlying}`;
    const f = m.get(key) ?? { name: r.underlying, exchange: r.exchange, fut: false, opt: false, monthly: false, market: marketOf(r) };
    if (r.instrument === "fut") f.fut = true;
    else f.opt = true;
    if (r.kind === "monthly") f.monthly = true;
    m.set(key, f);
  }
  const all = [...m.values()].sort((a, b) => a.name.localeCompare(b.name));
  return {
    indices: all.filter((f) => f.market === "indices"),
    mcx: all.filter((f) => f.market === "mcx"),
    stocks: all.filter((f) => f.market === "stocks"),
  };
}

const CHIP: Record<Market, string> = {
  indices: "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  mcx: "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  stocks: "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300",
};
const DOT: Record<Market, string> = { indices: "bg-emerald-400", mcx: "bg-amber-400", stocks: "bg-sky-400" };
const MARKET_LABEL: Record<Market, string> = { indices: "Indices", mcx: "MCX commodities", stocks: "Stocks" };

function Chip({ f, compact = false }: { f: Family; compact?: boolean }) {
  return (
    <span
      className={cn(
        "inline-flex max-w-full items-center gap-1 truncate rounded border px-1.5 py-0.5 text-[11px] leading-none",
        CHIP[f.market],
        f.monthly && "font-semibold",
      )}
      title={`${f.name} · ${[f.fut && "futures", f.opt && "options"].filter(Boolean).join(" + ")}${f.monthly ? " · monthly" : ""}`}
    >
      {f.name}
      {!compact && (
        <span className="font-mono text-[9px] opacity-70">{[f.fut && "F", f.opt && "O"].filter(Boolean).join("")}</span>
      )}
    </span>
  );
}

function Legend() {
  return (
    <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
      {(["indices", "stocks", "mcx"] as Market[]).map((m) => (
        <span key={m} className="inline-flex items-center gap-1.5">
          <span className={cn("size-2 rounded-full", DOT[m])} />
          {MARKET_LABEL[m]}
        </span>
      ))}
      <span className="inline-flex items-center gap-1.5">
        <span className="font-mono text-[10px]">F</span> futures · <span className="font-mono text-[10px]">O</span> options
      </span>
      <span className="inline-flex items-center gap-1.5">
        <span className="font-semibold text-foreground">Bold</span> monthly expiry
      </span>
    </div>
  );
}

export function ExpiriesPage() {
  const today = new Date();
  const [month, setMonth] = useState(new Date(today.getFullYear(), today.getMonth(), 1));
  const [scope, setScope] = useState<Scope>("all");
  const [selected, setSelected] = useState<string | null>(null);
  const [showStocks, setShowStocks] = useState(false);

  const first = new Date(month.getFullYear(), month.getMonth(), 1);
  const last = new Date(month.getFullYear(), month.getMonth() + 1, 0);
  // Pad to whole Mon-first weeks so the grid is complete.
  const gridStart = new Date(first);
  gridStart.setDate(first.getDate() - ((first.getDay() + 6) % 7));
  const gridEnd = new Date(last);
  gridEnd.setDate(last.getDate() + (6 - ((last.getDay() + 6) % 7)));
  const days: Date[] = [];
  for (const d = new Date(gridStart); d <= gridEnd; d.setDate(d.getDate() + 1)) days.push(new Date(d));

  const { data, isLoading, error } = useExpiries(iso(gridStart), iso(gridEnd));

  const rows = useMemo(
    () => (data?.rows ?? []).filter((r) => scope === "all" || marketOf(r) === (scope === "indices" ? "indices" : scope === "stocks" ? "stocks" : "mcx")),
    [data, scope],
  );

  const byDay = useMemo(() => {
    const m = new Map<string, ExpiryRow[]>();
    for (const r of rows) m.set(r.expiry, [...(m.get(r.expiry) ?? []), r]);
    return m;
  }, [rows]);

  const groups = useMemo(() => {
    const g = new Map<string, DayGroup>();
    for (const [day, list] of byDay) g.set(day, families(list));
    return g;
  }, [byDay]);

  // Upcoming: the next 30 days from today, by date.
  const upcoming = useMemo(() => {
    const todayIso = iso(today);
    return [...byDay.keys()]
      .filter((d) => d >= todayIso)
      .sort()
      .slice(0, 30)
      .map((d) => [d, groups.get(d)!] as const);
  }, [byDay, groups]);

  const selGroup = selected ? groups.get(selected) : undefined;
  const todayIso = iso(today);
  const hasStocks = (g?: DayGroup) => (g?.stocks.length ?? 0) > 0;

  return (
    <Page title="Expiry calendar">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-1">
          <Button variant="outline" size="icon" aria-label="Previous month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}>
            <ChevronLeft className="size-4" />
          </Button>
          <span className="min-w-40 text-center text-base font-semibold">
            {month.toLocaleString("en-IN", { month: "long", year: "numeric" })}
          </span>
          <Button variant="outline" size="icon" aria-label="Next month" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}>
            <ChevronRight className="size-4" />
          </Button>
        </div>
        <Button variant="ghost" size="sm" onClick={() => { setMonth(new Date(today.getFullYear(), today.getMonth(), 1)); setSelected(todayIso); }}>
          Today
        </Button>
        <div className="ml-auto inline-flex rounded-lg border border-border p-0.5 text-sm" role="tablist" aria-label="Market">
          {SCOPES.map((s) => (
            <button
              key={s.key}
              role="tab"
              aria-selected={scope === s.key}
              type="button"
              onClick={() => setScope(s.key)}
              className={cn(
                "rounded-md px-3 py-1 transition-colors",
                scope === s.key ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              {s.label}
            </button>
          ))}
        </div>
      </div>

      <div className="mb-3">
        <Legend />
      </div>

      {error && <p className="text-sm text-destructive">Could not load expiries: {(error as Error).message}</p>}
      {isLoading && <p className="text-sm text-muted-foreground">Loading expiries…</p>}

      <div className="grid gap-6 lg:grid-cols-[1fr_320px]">
        <div className="overflow-hidden rounded-xl border border-border">
          <div className="grid grid-cols-7 border-b border-border bg-muted/30 text-center font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
            {WEEKDAYS.map((w) => <div key={w} className="py-2">{w}</div>)}
          </div>
          <div className="grid grid-cols-7">
            {days.map((d) => {
              const key = iso(d);
              const g = groups.get(key);
              const inMonth = d.getMonth() === month.getMonth();
              const isToday = key === todayIso;
              const isSel = key === selected;
              const indexShown = g?.indices.slice(0, 4) ?? [];
              const indexMore = (g?.indices.length ?? 0) - indexShown.length;
              const mcxShown = g?.mcx.slice(0, 2) ?? [];
              const mcxMore = (g?.mcx.length ?? 0) - mcxShown.length;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setSelected(isSel ? null : key)}
                  className={cn(
                    "flex min-h-28 flex-col gap-1 border-b border-r border-border/60 p-1.5 text-left align-top transition-colors hover:bg-accent/40",
                    !inMonth && "bg-muted/20 opacity-50",
                    isSel && "bg-accent/70 ring-1 ring-inset ring-emerald-500/60",
                  )}
                >
                  <div className="flex items-center justify-between">
                    <span
                      className={cn(
                        "flex size-6 items-center justify-center rounded-full text-xs",
                        isToday ? "bg-emerald-500 font-semibold text-black" : "text-muted-foreground",
                      )}
                    >
                      {d.getDate()}
                    </span>
                    {hasStocks(g) && (
                      <span className="font-mono text-[10px] text-sky-400/80">{g!.stocks.length} stk</span>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {indexShown.map((f) => <Chip key={`i-${f.exchange}-${f.name}`} f={f} />)}
                    {indexMore > 0 && <span className="text-[10px] text-muted-foreground">+{indexMore}</span>}
                    {mcxShown.map((f) => <Chip key={`m-${f.name}`} f={f} compact />)}
                    {mcxMore > 0 && <span className="text-[10px] text-muted-foreground">+{mcxMore} MCX</span>}
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        <aside className="flex flex-col gap-4">
          {selected ? (
            <section className="rounded-xl border border-border p-4">
              <div className="mb-3 flex items-baseline justify-between">
                <h2 className="text-sm font-semibold">
                  {new Date(selected + "T00:00:00").toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "short" })}
                </h2>
                <button type="button" className="text-xs text-muted-foreground hover:text-foreground" onClick={() => setSelected(null)}>
                  Close
                </button>
              </div>
              {!selGroup && <p className="text-sm text-muted-foreground">Nothing expires this day.</p>}
              {selGroup && <GroupList g={selGroup} showStocks={showStocks} onToggleStocks={() => setShowStocks((v) => !v)} />}
            </section>
          ) : (
            <section className="rounded-xl border border-border p-4">
              <h2 className="mb-3 text-sm font-semibold">Next 30 days</h2>
              <ul className="flex flex-col divide-y divide-border/60">
                {upcoming.map(([day, g]) => (
                  <li key={day} className="py-2">
                    <button type="button" className="flex w-full items-start justify-between gap-3 text-left" onClick={() => setSelected(day)}>
                      <span className="w-14 shrink-0 font-mono text-xs text-muted-foreground">
                        {new Date(day + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" })}
                      </span>
                      <span className="flex flex-1 flex-wrap justify-end gap-1">
                        {[...g.indices, ...g.mcx].map((f) => <Chip key={`${f.exchange}-${f.name}`} f={f} />)}
                        {g.stocks.length > 0 && <span className="text-[10px] text-sky-400/80">{g.stocks.length} stocks</span>}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              {upcoming.length === 0 && <p className="text-sm text-muted-foreground">No upcoming expiries in this view.</p>}
            </section>
          )}
          {data && <p className="text-xs text-muted-foreground">As of {data.as_of}. NFO from NSE F&O bhavcopy, MCX and BFO from OpenAlgo.</p>}
        </aside>
      </div>
    </Page>
  );
}

function GroupList({ g, showStocks, onToggleStocks }: { g: DayGroup; showStocks: boolean; onToggleStocks: () => void }) {
  const section = (title: string, list: Family[], m: Market) =>
    list.length > 0 && (
      <div className="mb-3 last:mb-0">
        <div className="mb-1.5 text-[10px] font-mono tracking-widest text-muted-foreground uppercase">{title}</div>
        <div className="flex flex-wrap gap-1.5">
          {list.map((f) => <Chip key={`${f.exchange}-${f.name}`} f={{ ...f, market: m }} />)}
        </div>
      </div>
    );
  return (
    <>
      {section("Indices", g.indices, "indices")}
      {section("MCX", g.mcx, "mcx")}
      {g.stocks.length > 0 && (
        <div>
          <button type="button" onClick={onToggleStocks} className="text-xs text-sky-400 hover:underline">
            {showStocks ? "Hide" : "Show"} {g.stocks.length} stock expiries
          </button>
          {showStocks && <div className="mt-2 flex flex-wrap gap-1.5">{g.stocks.map((f) => <Chip key={`${f.exchange}-${f.name}`} f={f} />)}</div>}
        </div>
      )}
    </>
  );
}
