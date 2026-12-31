import { useMarketBrief } from "@/api/client";
import { whenIst } from "@/lib/day";
import { closeLine, dayName, flow, price, sectorLine, signedPct } from "@/lib/market";
import { cn } from "@/lib/utils";

/** For reading only: nothing here reaches the agents or the trading rules. */
export function MarketBrief({ now, className }: { now: number; className?: string }) {
  const { data, error } = useMarketBrief();
  if (error) return <p className={cn("text-sm text-muted-foreground", className)}>The market brief could not be loaded: {error.message}</p>;
  if (!data) return null;
  const { prices, flows, headlines, sources, close } = data;
  const nifty = close && prices.find((p) => p.key === "nifty");
  const summary = close ? [nifty && closeLine(nifty), sectorLine(close.sectors)].filter(Boolean) : [];
  const priced = sources.prices?.ok_at;
  return (
    <section className={cn("min-w-0", className)}>
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 className="text-sm font-semibold">{close ? "Closing brief" : "Morning brief"}</h2>
        {close ? <span className="text-xs text-muted-foreground">Indian shares closed {dayName(close.day, now)}</span> : priced && (
          <span className="text-xs text-muted-foreground">
            {prices.some((p) => p.trading) ? "Prices" : "Last close"}, checked {whenIst(priced, now)}
          </span>
        )}
      </div>
      <div className="border-y border-border">
        {prices.length > 0 && (
          <dl className={cn("grid grid-cols-2 gap-x-6 gap-y-3 py-3", close ? "sm:grid-cols-4" : "sm:grid-cols-3 lg:grid-cols-6")}>
            {prices.map((p) => (
              <div key={p.key} className="min-w-0">
                <dt className="text-xs text-muted-foreground">{p.label}</dt>
                <dd className="mt-0.5 font-mono text-sm tabular-nums">
                  {price(p)}
                  {p.change_pct != null && <span className="ml-2 text-xs text-muted-foreground">{signedPct(p.change_pct)}</span>}
                </dd>
              </div>
            ))}
          </dl>
        )}
        {summary.length > 0 && <p className="border-t border-border py-2.5 text-sm first:border-t-0">{summary.join(" ")}</p>}
        {flows && (
          <p className="border-t border-border py-2.5 text-sm text-muted-foreground first:border-t-0">
            Foreign funds {flow(flows.fii)}, Indian funds {flow(flows.dii)} of shares
            {" "}{dayName(flows.day, now)}
          </p>
        )}
        {headlines.length > 0 && (
          <ul className="border-t border-border py-1.5 first:border-t-0">
            {headlines.map((h) => (
              <li key={h.link}>
                <a href={h.link} target="_blank" rel="noopener noreferrer" className="group flex items-baseline justify-between gap-4 py-1.5 text-sm">
                  <span className="group-hover:underline">{h.title}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">{h.source}</span>
                </a>
              </li>
            ))}
          </ul>
        )}
        {!prices.length && !flows && !headlines.length && (
          <p className="py-4 text-sm text-muted-foreground">Nothing fetched yet. The first brief arrives after 06:00.</p>
        )}
      </div>
    </section>
  );
}
