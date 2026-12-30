import { Link } from "react-router-dom";

import { Pnl, StatusBadge } from "@/components/trading/bits";
import { type DayIdea, type DayTrade, dayRange, hhmm, type Lane } from "@/lib/day";
import { cn } from "@/lib/utils";

const TRADE: Record<DayTrade["kind"], { bar: string; label: string }> = {
  win: { bar: "bg-[var(--day-win)]", label: "Closed ahead" },
  loss: { bar: "bg-[var(--day-loss)]", label: "Closed behind" },
  open: { bar: "bg-[var(--day-open)]", label: "Open now" },
};

const pending = (s: DayIdea["status"]) => s === "proposed" || s === "reviewing";
const ideaColor = (s: DayIdea["status"]) =>
  pending(s) ? "bg-foreground" : s === "blocked" ? "bg-[var(--day-held)]" : "bg-muted-foreground";
const ideaText = (s: DayIdea["status"]) =>
  pending(s) ? "in review" : s === "blocked" ? "held by the risk check" : s === "vetoed" ? "not taken" : s;

const tradeHref = (t: DayTrade) => (t.position.decision_id ? `/decisions/${t.position.decision_id}` : "/positions");
const span = (t: DayTrade) =>
  `${t.carried ? "from an earlier day" : hhmm(t.start)} to ${t.kind === "open" ? "now" : hhmm(t.end)}`;

const ROW = 44;

/** The day as lanes, one per desk, with a line at the current time. Below `lg` each desk's name sits above its lane. */
export function DayLanes({ lanes, now }: { lanes: Lane[]; now: number }) {
  const [from, to] = dayRange(lanes, now);
  const x = (min: number) => ((Math.min(to, Math.max(from, min)) - from) / (to - from)) * 100;
  const ticksEvery = (step: number) => {
    const out: number[] = [];
    for (let t = Math.ceil(from / step) * step; t < to; t += step) out.push(t);
    return out;
  };
  const long = to - from > 600;
  const scales = [
    { ticks: ticksEvery(long ? 180 : 120), cls: "lg:hidden" },
    { ticks: ticksEvery(long ? 120 : 60), cls: "hidden lg:inline" },
  ];
  return (
    <section aria-label="Trades today" className="grid grid-cols-1 lg:grid-cols-[8.5rem_minmax(0,1fr)]">
      <div className="hidden lg:block" />
      <div className="relative h-7 font-mono text-xs text-muted-foreground" aria-hidden>
        {scales.map(({ ticks, cls }) =>
          ticks.map((t) => (
            <span key={cls + t} className={cn("absolute top-0", t !== from && "-translate-x-1/2", cls)} style={{ left: `${x(t)}%` }}>{hhmm(t)}</span>
          )),
        )}
      </div>
      {lanes.map((l) => (
        <div key={l.key} className="contents">
          <div className="flex min-w-0 items-baseline justify-between gap-3 border-t border-border pt-2 pb-1 lg:flex-col lg:items-start lg:justify-center lg:gap-0 lg:py-2 lg:pr-3">
            <span className="text-sm leading-tight font-medium">{l.name}</span>
            <span className="text-xs text-muted-foreground">
              {l.open == null || l.close == null ? "Market closed" : l.close - l.open >= 1440 ? "All day" : `${hhmm(l.open)} to ${hhmm(l.close)}`}
            </span>
          </div>
          <div className="relative lg:border-t lg:border-border" style={{ minHeight: Math.max(1, l.rows.length) * ROW + 14 }}>
            {l.open != null && l.close != null && (
              <div className="absolute inset-y-0 bg-muted/40" style={{ left: `${x(l.open)}%`, width: `${x(l.close) - x(l.open)}%` }} />
            )}
            {l.rows.flatMap((row, i) =>
              row.map((t) => (
                <Link key={t.id} to={tradeHref(t)} title={`${t.label}, ${span(t)}`} aria-label={`${t.label}, ${span(t)}, ${TRADE[t.kind].label}`}
                      className={cn("@container absolute z-10 flex h-8 min-w-2.5 items-center overflow-hidden rounded-md text-xs font-medium whitespace-nowrap text-zinc-950 hover:brightness-110 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground",
                        TRADE[t.kind].bar)}
                      style={{ left: `${x(t.start)}%`, width: `${x(t.end) - x(t.start)}%`, top: i * ROW + 8 }}>
                  <span className="hidden truncate px-1.5 @min-[2.75rem]:inline">
                    {t.label.split(" ")[0]}<span className="hidden @min-[5.5rem]:inline"> {t.label.split(" ")[1]}</span>
                  </span>
                </Link>
              )),
            )}
            {l.ideas.map((d) => (
              <Link key={d.id} to={`/decisions/${d.id}`} title={`${hhmm(d.at)} ${d.label}: ${ideaText(d.status)}`}
                    aria-label={`${hhmm(d.at)} ${d.label}, ${ideaText(d.status)}`}
                    className="absolute bottom-0 z-10 grid h-3.5 w-3.5 -translate-x-1/2 place-items-center" style={{ left: `${x(d.at)}%` }}>
                <span className={cn("size-2 rounded-full", ideaColor(d.status), pending(d.status) && "motion-safe:animate-pulse")} />
              </Link>
            ))}
            <div className="absolute inset-y-0 z-20 w-0.5 -translate-x-1/2 bg-foreground" style={{ left: `${x(now)}%` }} aria-hidden />
          </div>
        </div>
      ))}
      <div className="hidden lg:block" />
      <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1.5 text-xs text-muted-foreground">
        {Object.values(TRADE).map((t) => (
          <span key={t.label} className="inline-flex items-center gap-2"><span className={cn("size-2.5 rounded-sm", t.bar)} />{t.label}</span>
        ))}
        <span className="inline-flex items-center gap-2"><span className="size-2 rounded-full bg-[var(--day-held)]" />Held by the risk check</span>
        <span className="inline-flex items-center gap-2"><span className="size-2 rounded-full bg-muted-foreground" />Not taken</span>
        <span className="inline-flex items-center gap-2"><span className="size-2 rounded-full bg-foreground" />In review</span>
        <span>Vertical line: now, {hhmm(now)}</span>
      </div>
    </section>
  );
}

/** Phones and tablets: the details behind the lanes, read top to bottom, newest first. */
export function DayAgenda({ lanes, now }: { lanes: Lane[]; now: number }) {
  const deskName = new Map(lanes.map((l) => [l.key, l.name]));
  const items = [
    ...lanes.flatMap((l) => l.rows.flat()).map((t) => ({ at: t.kind === "open" ? now : t.end, id: t.id, trade: t, idea: null })),
    ...lanes.flatMap((l) => l.ideas).map((d) => ({ at: d.at, id: d.id, trade: null, idea: d })),
  ].sort((a, b) => b.at - a.at);
  if (!items.length) {
    return <p className="border-y border-border py-5 text-sm text-muted-foreground">Nothing yet today. Trades and ideas appear here as the desks scan.</p>;
  }
  return (
    <ol aria-label="Trades and ideas today, newest first" className="divide-y divide-border border-y border-border">
      {items.map(({ id, trade: t, idea: d }) => (
        <li key={id}>
          <Link to={t ? tradeHref(t) : `/decisions/${d!.id}`} className="flex min-h-14 items-stretch gap-3 py-2.5 active:bg-accent/40">
            <span className={cn("w-1 shrink-0 rounded-full", t ? TRADE[t.kind].bar : ideaColor(d!.status))} aria-hidden />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-medium">{t ? t.label : d!.label}</span>
              <span className="block truncate text-xs text-muted-foreground">
                {t ? `${deskName.get(t.desk) ?? t.desk}, ${span(t)}` : `${deskName.get(d!.desk) ?? d!.desk}, ${hhmm(d!.at)}`}
              </span>
            </span>
            <span className="flex shrink-0 flex-col items-end justify-center gap-1">
              {t ? (t.kind === "open" ? <span className="text-xs text-muted-foreground">Open now</span> : <Pnl value={t.position.net_pnl} />)
                : <StatusBadge status={d!.status} />}
            </span>
          </Link>
        </li>
      ))}
    </ol>
  );
}
