import { useCosts, useDailyCharts } from "@/api/client";
import { BarChart, lastNDays } from "@/components/charts/BarChart";
import { dollars, Private } from "@/components/trading/Private";

/** The last 14 days: decisions by outcome, net P&L, win rate and LLM spend. */
export function DailyCharts() {
  const charts = useDailyCharts(14);
  const costs = useCosts();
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
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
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
        format={(n) => <Private>{n.toLocaleString("en-IN", { maximumFractionDigits: 0 })}</Private>}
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
        format={(n) => dollars(n)}
        series={[{ key: "cost", label: "Spend", color: "var(--chart-filled)" }]}
      />
    </div>
  );
}
