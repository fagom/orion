import { Eye, EyeOff } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import {
  useAccount, useDecisions, useDesksStatus, useFirmStatus, useLive, usePositions, useRunner,
} from "@/api/client";
import { useInboxCount } from "@/components/layout/Sidebar";
import { useNow } from "@/components/trading/Presence";
import { Private } from "@/components/trading/Private";
import { hhmm, istDay, istMinute, nextScan, whenIst } from "@/lib/day";
import { signedPct } from "@/lib/market";
import { setOverviewView } from "@/lib/overviewView";
import { useAmountsHidden } from "@/lib/privacy";
import { headline, type QuietDesk, quietDesks, quietEvent } from "@/lib/quiet";
import { cn, formatInr } from "@/lib/utils";

const PEEK_MS = 5_000;

const RULE: Record<QuietDesk["tone"], string> = {
  closed: "border-border",
  live: "border-orion-accent/50",
  held: "border-[var(--day-held)]/50",
};

const signed = (n: number) => `${n > 0 ? "+" : n < 0 ? "−" : ""}${formatInr(Math.abs(Math.round(n)))}`;

/** One calm sentence instead of numbers, for a screen other people can see. Peek shows the day for five
 * seconds: as an amount, or as a share of the paper capital while amounts are hidden. */
export function QuietOverview() {
  const now = useNow(15_000);
  const hidden = useAmountsHidden();
  const status = useFirmStatus();
  const account = useAccount();
  const runner = useRunner();
  const desks = useDesksStatus();
  const open = usePositions("open");
  const decisions = useDecisions(istDay(now));
  const live = useLive(0);
  const inbox = useInboxCount();

  const [peek, setPeek] = useState(false);
  useEffect(() => {
    if (!peek) return;
    const id = setTimeout(() => setPeek(false), PEEK_MS);
    return () => clearTimeout(id);
  }, [peek]);

  const s = status.data;
  const a = account.data;
  const positions = open.data ?? [];
  const byDesk: Record<string, number> = {};
  for (const p of positions) byDesk[p.desk_key] = (byDesk[p.desk_key] ?? 0) + 1;

  const halted = Boolean(a?.halted);
  const waiting = inbox - (halted ? 1 : 0);
  const next = nextScan(desks.data ?? [], now);
  const last = live.data?.events.find((e) => !(e.kind === "scan" && e.outcome === "quiet"));
  const pnl = a?.snapshot?.paper_day_pnl ?? s?.day_pnl;
  const limit = a?.paper_loss_limit_inr;
  const capital = a?.paper_capital_inr;

  const title = peek
    ? pnl == null ? "No figures yet" : hidden && capital ? `${signedPct((pnl / capital) * 100)} today` : <><Private>{signed(pnl)}</Private> today</>
    : headline({
        loaded: Boolean(s && desks.data && open.data), failed: [status, desks, open].some((q) => q.error), halted,
        running: runner.data?.embedded ? runner.data.running : null, waiting, open: positions.length,
      });
  const openText = positions.length === 1 ? "one item open" : positions.length ? `${positions.length} items open` : "nothing open";

  return (
    <div className="mx-auto flex min-h-[calc(100dvh-14rem)] max-w-5xl flex-col justify-between gap-12 py-2 md:min-h-[calc(100dvh-11rem)] md:py-6">
      <div className="flex justify-end">
        <button type="button" onClick={() => setPeek(!peek)} aria-pressed={peek} title="Shows today's paper result for five seconds"
                className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-border px-3.5 text-sm text-muted-foreground transition-colors hover:text-foreground">
          {peek ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
          {peek ? "Hide now" : "Peek"}
        </button>
      </div>

      <div aria-live="polite">
        <h2 className="text-3xl leading-tight font-normal tracking-tight text-foreground/85 md:text-[2.75rem]">{title}</h2>
        <p className="mt-3 text-base text-muted-foreground">
          {peek ? (
            <>{limit ? `${Math.round(Math.min(100, Math.max(0, (-(pnl ?? 0) / limit) * 100)))}% of the daily limit used, ` : ""}{openText}.</>
          ) : (
            <>
              {next ? `Next check at ${whenIst(next.at, now)}. ` : ""}
              {inbox ? <Link to="/inbox" className="underline decoration-border underline-offset-4 hover:text-foreground">Open the inbox</Link> : "Nothing is waiting for you."}
            </>
          )}
        </p>
      </div>

      <ul className="grid grid-cols-2 gap-x-5 gap-y-6 lg:grid-cols-4">
        {quietDesks(desks.data ?? [], byDesk, decisions.data ?? [], now).map((d) => (
          <li key={d.key} className={cn("border-t pt-3 text-sm", RULE[d.tone])}>
            <span className="block text-foreground/85">{d.name}</span>
            <span className="block text-muted-foreground">{d.text}</span>
          </li>
        ))}
      </ul>

      <div className="flex flex-wrap items-center justify-between gap-x-8 gap-y-2 text-xs text-muted-foreground">
        <span>{last ? `Last event ${hhmm(istMinute(last.at))}: ${quietEvent(last)}` : "No events yet today"}</span>
        <button type="button" onClick={() => setOverviewView("full")} className="min-h-10 hover:text-foreground">Open full overview</button>
      </div>
    </div>
  );
}
