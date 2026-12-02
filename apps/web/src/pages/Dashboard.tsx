import { Bot, CircleDollarSign, ExternalLink, Landmark, ShieldCheck, Wallet } from "lucide-react";
import { Link } from "react-router-dom";

import {
  type AgentData,
  useAccount,
  useActivity,
  useAgentsStatus,
  useConfigList,
  useCosts,
  useDailyCharts,
  useDecisions,
  useFirmStatus,
  useLtOrders,
} from "@/api/client";
import { BarChart, lastNDays } from "@/components/charts/BarChart";
import { EmptyState, Page, SectionTitle } from "@/components/layout/Layout";
import { DecisionTable, Pnl } from "@/components/trading/bits";
import { AgentDot, Countdown, statusLabel } from "@/components/trading/Presence";
import { formatInr, formatUsd } from "@/lib/utils";

import { ActivityList } from "./Activity";
import { AgentAvatar } from "./Agents";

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
  const approvals = useLtOrders("pending_approval");
  const activity = useActivity({ limit: 10 });
  const decisions = useDecisions();
  const charts = useDailyCharts(14);
  const costs = useCosts();
  const list = agents.data ?? [];
  const enabled = list.filter((a) => a.data.enabled).length;
  const s = status.data;

  const days = lastNDays(14);
  const byDay = (rows: { day: string }[] | undefined) => new Map((rows ?? []).map((r) => [r.day, r]));
  const decisionRows = charts.data?.decisions ?? [];
  const decisionData = days.map((day) => ({
    day,
    values: Object.fromEntries(
      ["blocked", "filled", "vetoed"].map((st) => [st, decisionRows.find((r) => r.day === day && r.status === st)?.n ?? 0]),
    ),
  }));
  const pnlByDay = byDay(charts.data?.pnl);
  const pnlData = days.map((day) => {
    const v = (pnlByDay.get(day) as { net_pnl: number } | undefined)?.net_pnl ?? 0;
    return { day, values: { up: Math.max(v, 0), down: Math.min(v, 0) } };
  });
  const winData = days.map((day) => {
    const r = pnlByDay.get(day) as { wins: number; closed: number } | undefined;
    return { day, values: { rate: r && r.closed ? Math.round((r.wins / r.closed) * 100) : 0 } };
  });
  const costByDay = byDay(costs.data?.daily);
  const costData = days.map((day) => ({
    day,
    values: { cost: (costByDay.get(day) as { cost_usd: number } | undefined)?.cost_usd ?? 0 },
  }));

  return (
    <Page title="Dashboard">
      <SectionTitle>Agents</SectionTitle>
      <div className="mb-10 grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
        {(statuses.data ?? []).slice(0, 4).map((a) => (
          <div key={a.key} className="flex min-h-48 flex-col border border-border">
            <div className="flex items-center gap-2 p-3">
              <AgentDot status={a.status} />
              <AgentAvatar name={a.name} size="sm" />
              <span className="text-sm">{a.name}</span>
              <Link to={`/agents/${a.key}`} className="ml-auto text-muted-foreground hover:text-foreground" aria-label="Open">
                <ExternalLink className="size-3.5" />
              </Link>
            </div>
            <p className="px-3 text-xs text-muted-foreground">
              {statusLabel(a.status)}
              {a.next && a.status !== "working" && (
                <> · next {a.next.includes("T") ? <Countdown to={a.next} /> : a.next}</>
              )}
            </p>
            <div className="m-3 border border-border px-3 py-2 text-sm">
              {a.doing ? (
                <span className="text-[var(--status-agent-running)]">{a.doing.doing}…</span>
              ) : a.last_run?.symbol && a.last_run.decision_id ? (
                <Link to={`/decisions/${a.last_run.decision_id}`} className="hover:underline">
                  Last: {a.last_run.purpose} · {a.last_run.symbol} · {a.last_run.action ?? a.last_run.status}
                </Link>
              ) : (
                <span className="text-muted-foreground">{a.note}</span>
              )}
            </div>
            <div className="mt-auto flex justify-between border-t border-border px-3 py-2 font-mono text-xs text-muted-foreground">
              <span>{a.runs_today} runs today</span>
              <span>{formatUsd(a.cost_today)}</span>
            </div>
          </div>
        ))}
      </div>

      <div className="mb-10 grid grid-cols-2 divide-x divide-border border-y border-border xl:grid-cols-5">
        <KpiTile
          value={account.data?.balance != null ? formatInr(account.data.balance) : "—"}
          label="Account balance"
          sub={
            account.data?.snapshot?.broker_day_pnl != null ? (
              <>today <Pnl value={account.data.snapshot.broker_day_pnl} /> · available {formatInr(account.data.snapshot.available_cash ?? 0)}</>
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
          value={formatUsd(s?.month_llm_usd ?? 0)}
          label="Month LLM spend"
          sub={s ? `of ${formatUsd(s.llm_budget_usd)} budget` : "…"}
          icon={CircleDollarSign}
        />
        <KpiTile value={String(approvals.data?.length ?? 0)} label="Pending approvals"
                 sub={approvals.data?.length ? <Link to="/inbox" className="hover:underline">Review in the Inbox</Link> : "Nothing waiting"}
                 icon={ShieldCheck} />
      </div>

      <div className="mb-10 grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
        <BarChart
          title="Decisions by outcome"
          subtitle="Last 14 days"
          data={decisionData}
          series={[
            { key: "blocked", label: "Blocked", color: "var(--chart-blocked)" },
            { key: "filled", label: "Filled", color: "var(--chart-filled)" },
            { key: "vetoed", label: "Vetoed", color: "var(--chart-vetoed)" },
          ]}
        />
        <BarChart
          title="Net P&L by day"
          subtitle="Last 14 days · ₹"
          signed
          data={pnlData}
          format={(n) => n.toLocaleString("en-IN", { maximumFractionDigits: 0 })}
          series={[
            { key: "up", label: "Gain", color: "var(--chart-pnl-up)" },
            { key: "down", label: "Loss", color: "var(--chart-pnl-down)" },
          ]}
        />
        <BarChart
          title="Win rate"
          subtitle="Last 14 days · % of closed trades"
          data={winData}
          format={(n) => `${n}%`}
          series={[{ key: "rate", label: "Win rate", color: "var(--chart-filled)" }]}
        />
        <BarChart
          title="LLM spend"
          subtitle="Last 14 days · $"
          data={costData}
          format={(n) => formatUsd(n)}
          series={[{ key: "cost", label: "Spend", color: "var(--chart-filled)" }]}
        />
      </div>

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
          <SectionTitle>Recent activity</SectionTitle>
          <ActivityList items={activity.data ?? []} />
        </div>
      </div>
    </Page>
  );
}
