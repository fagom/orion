import { LayoutDashboard, Moon } from "lucide-react";
import { useMemo } from "react";
import { Link } from "react-router-dom";

import {
  useAccount, useAgentsStatus, useDecisions, useDesksStatus, useFirmStatus, useLive, useLtOrders, usePendingProposals, usePositions, useRunner,
} from "@/api/client";
import { Page } from "@/components/layout/Layout";
import { EventFeed, useFreshIds } from "@/components/live/Live";
import { DayAgenda, DayLanes } from "@/components/today/DayTimeline";
import { MarketBrief } from "@/components/today/MarketBrief";
import { NextScan } from "@/components/today/NextScan";
import { QuietOverview } from "@/components/today/QuietOverview";
import { ApprovalCard } from "@/components/trading/Approvals";
import { ProposalCard } from "@/components/trading/Research";
import { Pnl } from "@/components/trading/bits";
import { useNow } from "@/components/trading/Presence";
import { dollars, PrivateText, rupees } from "@/components/trading/Private";
import { Stat, StatStrip } from "@/components/trading/Stats";
import { comingUp, ideasOn, istDay, istMinute, lanesFor, tradesOn, whenIst } from "@/lib/day";
import { setOverviewView, useOverviewView } from "@/lib/overviewView";
import { useAmountsHidden } from "@/lib/privacy";
import { cn } from "@/lib/utils";

import { LiveBadge } from "./Live";

const pct = (n: number, of: number) => {
  const v = (n / of) * 100;
  return `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(2)}%`;
};
const used = (loss: number | null | undefined, limit: number | null | undefined) =>
  limit ? Math.min(100, Math.max(0, (-(loss ?? 0) / limit) * 100)) : null;

function Heading({ children, to, link }: { children: string; to?: string; link?: string }) {
  return (
    <div className="mb-3 flex items-baseline justify-between gap-3">
      <h2 className="text-sm font-semibold">{children}</h2>
      {to && <Link to={to} className="text-xs text-muted-foreground hover:text-foreground">{link}</Link>}
    </div>
  );
}

const VIEWS = [
  { key: "full", label: "Full", icon: LayoutDashboard, title: "Everything about today" },
  { key: "quiet", label: "Quiet", icon: Moon, title: "One calm screen without numbers" },
] as const;

function ViewSwitch() {
  const view = useOverviewView();
  return (
    <div role="group" aria-label="Overview style" className="flex rounded-md border border-border p-0.5">
      {VIEWS.map(({ key, label, icon: Icon, title }) => (
        <button key={key} type="button" onClick={() => setOverviewView(key)} aria-pressed={view === key} title={title}
                className={cn("inline-flex h-8 items-center gap-1.5 rounded px-2.5 text-xs transition-colors",
                  view === key ? "bg-muted text-foreground" : "text-muted-foreground hover:text-foreground")}>
          <Icon className="size-3.5" /> {label}
        </button>
      ))}
    </div>
  );
}

export function TodayPage() {
  const quiet = useOverviewView() === "quiet";
  const runner = useRunner();
  return (
    <Page title="Overview" actions={<>{!quiet && <LiveBadge running={Boolean(runner.data?.running)} />}<ViewSwitch /></>}>
      {quiet ? <QuietOverview /> : <FullOverview />}
    </Page>
  );
}

function FullOverview() {
  const now = useNow(15_000);
  const day = istDay(now);
  const nowMin = istMinute(now);
  const hidden = useAmountsHidden();

  const status = useFirmStatus();
  const account = useAccount();
  const desks = useDesksStatus();
  const agents = useAgentsStatus();
  const recent = usePositions("all");
  const open = usePositions("open");
  const decisions = useDecisions(day);
  const approvals = useLtOrders("pending_approval");
  const proposals = usePendingProposals().data ?? [];
  const live = useLive(0);
  const events = live.data?.events ?? [];
  const fresh = useFreshIds(events.map((e) => e.id));

  // Open trades first: that list refreshes faster and can include ones older than the recent page.
  const lanes = useMemo(
    () => lanesFor(
      desks.data ?? [],
      tradesOn(day, nowMin, [...(open.data ?? []), ...(recent.data ?? [])]),
      ideasOn(day, decisions.data ?? []),
      20,
    ),
    [desks.data, open.data, recent.data, decisions.data, day, nowMin],
  );
  const upcoming = comingUp(desks.data ?? [], now);

  const s = status.data;
  const a = account.data;
  const snap = a?.snapshot;
  const orders = approvals.data ?? [];
  const halt = a?.halted ? a.halt : null;
  const working = (agents.data ?? []).filter((x) => x.status === "working").length;
  const onDuty = (agents.data ?? []).filter((x) => x.status === "working" || x.status === "on_duty").length;
  const paperUsed = used(snap?.paper_day_pnl ?? s?.day_pnl, a?.paper_loss_limit_inr);
  const failed = [status, desks, open, recent, decisions].find((q) => q.error)?.error;
  // With amounts hidden, a share of the total says how the day is going without giving away its size.
  const share = (n: number | null | undefined, of: number | null | undefined) =>
    hidden && n != null && of ? <span>{pct(n, of)}</span> : <Pnl value={n} />;

  return (
    <>
      <NextScan desks={desks.data} />
      {failed && <p className="mt-2 text-sm text-destructive">Some of today could not be loaded: {failed.message}</p>}

      <div className="mt-4">
        <StatStrip cols={6}>
          <Stat label="Paper today" value={share(s?.day_pnl ?? 0, a?.paper_capital_inr)}
                sub={s ? `${s.open_positions} open, ${s.trades_today} ${s.trades_today === 1 ? "trade" : "trades"}` : "…"} />
          <Stat label="My account today" value={share(snap?.broker_day_pnl, a?.balance)}
                sub={snap?.broker_error ? "broker unreachable" : a?.loss_limit_inr != null ? <>halts at −{rupees(a.loss_limit_inr)}</> : "—"} />
          <Stat label="Account balance" value={a?.balance != null ? rupees(a.balance) : "—"}
                sub={snap?.available_cash != null ? <>{rupees(snap.available_cash)} available</> : "waiting for the first reading"} />
          <Stat label="Daily limit" value={paperUsed != null ? `${Math.round(paperUsed)}%` : "—"} meter={paperUsed}
                sub={a?.paper_loss_limit_inr != null ? <>used of {rupees(a.paper_loss_limit_inr)}</> : "no limit set"} />
          <Stat label="AI spend, month"
                value={!s ? "—" : hidden && s.llm_budget_usd ? `${Math.round((s.month_llm_usd / s.llm_budget_usd) * 100)}%` : dollars(s.month_llm_usd)}
                sub={s ? <>of {dollars(s.llm_budget_usd)}</> : "…"} />
          <Stat label="Agents on duty" value={onDuty} sub={`${working} working now`} />
        </StatStrip>
      </div>

      <div className="mt-6 lg:mt-8"><DayLanes lanes={lanes} now={nowMin} /></div>

      <MarketBrief now={now} className="mt-8 lg:mt-10" />
      <div className="mt-8 grid grid-cols-1 gap-8 lg:mt-10 xl:grid-cols-3">
        <section>
          <Heading to="/inbox" link="Open inbox">Needs you</Heading>
          <div className="flex flex-col gap-3">
            {halt && (
              <div className="rounded-md border border-destructive/40 p-4 text-sm">
                <span className="font-medium">Trading is halted for today.</span>{" "}
                <span className="text-muted-foreground"><PrivateText text={halt.reason} /></span>
              </div>
            )}
            {orders.map((o) => <ApprovalCard key={o.id} o={o} />)}
            {proposals.map((p) => <ProposalCard key={p.id} p={p} />)}
            {!halt && !orders.length && !proposals.length && <p className="border-y border-border py-4 text-sm text-muted-foreground">Nothing is waiting for you.</p>}
          </div>
        </section>
        <section className="lg:hidden">
          <Heading to="/decisions" link="All decisions">Today so far</Heading>
          <DayAgenda lanes={lanes} now={nowMin} />
        </section>
        <section className="min-w-0">
          <Heading to="/live" link="Open live view">Just happened</Heading>
          <EventFeed events={events} fresh={fresh} limit={5} hideQuietScans />
        </section>
        <section>
          <Heading to="/floor" link="Open the floor">Coming up</Heading>
          {upcoming.length ? (
            <ul className="divide-y divide-border border-y border-border">
              {upcoming.slice(0, 6).map((u) => (
                <li key={u.key} className="flex gap-4 py-2.5 text-sm">
                  <span className="w-18 shrink-0 font-mono text-xs leading-5 text-muted-foreground">{whenIst(u.at, now)}</span>
                  <span><span className="font-medium">{u.name}</span> <span className="text-muted-foreground">{u.text}</span></span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="border-y border-border py-4 text-sm text-muted-foreground">No desk has a scan scheduled.</p>
          )}
        </section>
      </div>
    </>
  );
}
