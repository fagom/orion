import { Bot, CircleDollarSign, Landmark, ShieldCheck, Wallet } from "lucide-react";
import { Link } from "react-router-dom";

import {
  type AgentData,
  useAccount,
  useAgentsStatus,
  useConfigList,
  useDecisions,
  useFirmStatus,
  useDesksStatus,
  useLive,
  useLtOrders,
  usePendingProposals,
  useRunner,
} from "@/api/client";
import { DailyCharts } from "@/components/charts/DailyCharts";
import { EmptyState, Page, SectionTitle } from "@/components/layout/Layout";
import { DecisionTable, Pnl } from "@/components/trading/bits";
import { AgentBoard, DeskStrip, EventFeed, PipelineStage, useFreshIds } from "@/components/live/Live";
import { dollars, rupees } from "@/components/trading/Private";

import { LiveBadge } from "./Live";

function KpiTile({
  value,
  label,
  sub,
  icon: Icon,
}: {
  value: React.ReactNode;
  label: string;
  sub: React.ReactNode;
  icon: React.ComponentType<{ className?: string }>;
}) {
  return (
    <div className="flex flex-col gap-1 p-5">
      <div className="flex items-start justify-between">
        <span className="font-mono text-2xl font-medium sm:text-3xl">{value}</span>
        <Icon className="size-4 text-muted-foreground" />
      </div>
      <span className="text-sm">{label}</span>
      <span className="text-xs text-muted-foreground">{sub}</span>
    </div>
  );
}

export function Dashboard() {
  const agents = useConfigList<AgentData>("agent");
  const statuses = useAgentsStatus();
  const status = useFirmStatus();
  const account = useAccount();
  const orders = useLtOrders("pending_approval");
  const proposals = usePendingProposals();
  const waiting = (orders.data?.length ?? 0) + (proposals.data?.length ?? 0);
  const runner = useRunner();
  const desks = useDesksStatus();
  const live = useLive(0);
  const liveEvents = live.data?.events ?? [];
  const liveJourneys = live.data?.journeys ?? [];
  const freshEvents = useFreshIds(liveEvents.map((e) => e.id));
  const freshJourneys = useFreshIds(liveJourneys.map((j) => j.id));
  const decisions = useDecisions();
  const list = agents.data ?? [];
  const enabled = list.filter((a) => a.data.enabled).length;
  const s = status.data;

  return (
    <Page title="Dashboard">
      <div className="mb-3 flex items-center gap-3">
        <SectionTitle>Live</SectionTitle>
        <span className="-mt-3"><LiveBadge running={Boolean(runner.data?.running)} /></span>
        <Link to="/live" className="-mt-3 ml-auto text-xs text-muted-foreground hover:text-foreground">Open live view →</Link>
      </div>
      <div className="mb-4"><DeskStrip desks={desks.data ?? []} events={liveEvents} /></div>
      <div className="mb-10 grid grid-cols-1 gap-4 xl:grid-cols-2">
        <AgentBoard agents={statuses.data ?? []} events={liveEvents} fresh={freshEvents} limit={4} />
        <PipelineStage journeys={liveJourneys} fresh={freshJourneys} max={6} compact />
      </div>

      <div className="mb-10 grid grid-cols-2 divide-x divide-border border-y border-border xl:grid-cols-5">
        <KpiTile
          value={account.data?.balance != null ? rupees(account.data.balance) : "—"}
          label="Account balance"
          sub={
            account.data?.snapshot?.broker_day_pnl != null ? (
              <>today <Pnl value={account.data.snapshot.broker_day_pnl} /> · available {rupees(account.data.snapshot.available_cash ?? 0)}</>
            ) : account.data?.snapshot?.broker_error ? "broker unreachable" : "waiting for the first reading"
          }
          icon={Landmark}
        />
        <KpiTile
          value={String((statuses.data ?? []).filter((a) => a.status === "working" || a.status === "on_duty").length)}
          label="Agents on duty"
          sub={`${enabled} enabled · ${(statuses.data ?? []).filter((a) => a.status === "working").length} working now`}
          icon={Bot}
        />
        <KpiTile
          value={<Pnl value={s?.day_pnl ?? 0} />}
          label="Today's paper P&L"
          sub={s ? `${s.open_positions} open · ${s.trades_today} ${s.trades_today === 1 ? "trade" : "trades"} · ${s.trading_enabled ? "trading on" : "kill switch on"}` : "…"}
          icon={Wallet}
        />
        <KpiTile
          value={dollars(s?.month_llm_usd ?? 0)}
          label="Month LLM spend"
          sub={s ? <>of {dollars(s.llm_budget_usd)} budget</> : "…"}
          icon={CircleDollarSign}
        />
        <KpiTile value={String(waiting)} label="Pending approvals"
                 sub={waiting ? <Link to="/inbox" className="hover:underline">Review in the Inbox</Link> : "Nothing waiting"}
                 icon={ShieldCheck} />
      </div>

      <div className="mb-10"><DailyCharts /></div>

      <div className="grid grid-cols-1 gap-8 xl:grid-cols-2">
        <div>
          <SectionTitle>Recent decisions</SectionTitle>
          {decisions.data?.length ? (
            <DecisionTable rows={decisions.data.slice(0, 10)} compact />
          ) : (
            <EmptyState
              title="No trade decisions yet"
              body="Run the intraday runner, or use “Scan now” on the Floor. Every decision appears here with each agent's verdict and the risk gate result."
            />
          )}
        </div>
        <div>
          <SectionTitle>Live feed</SectionTitle>
          <EventFeed events={liveEvents} fresh={freshEvents} limit={12} />
        </div>
      </div>
    </Page>
  );
}
