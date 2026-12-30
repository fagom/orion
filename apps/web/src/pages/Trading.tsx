import { Bot, CircleCheck, CircleX, Gauge, Info, ShieldCheck, ShieldX, Wallet } from "lucide-react";
import { Link, useParams } from "react-router-dom";

import {
  type AgentRun,
  type ReviewStep,
  useConfigList,
  useCosts,
  useDecision,
  useAccount,
  useDecisions,
  useDesksStatus,
  useFirmStatus,
  useKinds,
  useLatestChains,
  usePositions,
  useRecorderRuns,
  useRunner,
  useScans,
} from "@/api/client";
import { EmptyState, Page, SectionTitle } from "@/components/layout/Layout";
import { DeskTable, RunnerPill } from "@/components/trading/Presence";
import { Stat, StatStrip } from "@/components/trading/Stats";
import { DecisionTable, deskHref, Pnl, PositionTable, price, setupLabel, Side, StatusBadge } from "@/components/trading/bits";
import { dollars, Private, PrivateText, rupees } from "@/components/trading/Private";
import { isMoneyKey } from "@/lib/privacy";
import { cn, timeAgo } from "@/lib/utils";

/** Whole rupees with Indian grouping, for compact sub-lines. */

const todayIst = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });

// ------------------------------------------------------------------ floor ---

export function FloorPage() {
  const status = useFirmStatus();
  const account = useAccount();
  const runner = useRunner();
  const open = usePositions("open");
  const today = useDecisions(todayIst());
  const deskStatus = useDesksStatus();
  const s = status.data;
  const a = account.data;
  const snap = a?.snapshot;
  const pct = (pnl: number | null | undefined, lim: number | null | undefined) =>
    lim ? Math.min(100, Math.max(0, (-(pnl ?? 0) / lim) * 100)) : null;
  const halted = a?.halted;

  return (
    <Page
      title="Floor"
      actions={
        <RunnerPill running={runner.data?.running} embedded={runner.data?.embedded}
                    lastScan={runner.data?.db.last_scan_at} error={runner.data?.last_error} />
      }
    >
      <StatStrip cols={6}>
        <Stat
          label="Account balance"
          value={a?.balance != null ? rupees(a.balance) : "—"}
          sub={snap?.broker_error ? "broker unreachable"
            : snap?.available_cash != null ? <>{rupees(snap.available_cash)} available</>
            : "waiting for the first reading"}
        />
        <Stat
          label="Account P&L today"
          value={<Pnl value={snap?.broker_day_pnl ?? null} />}
          meter={pct(snap?.broker_day_pnl, a?.loss_limit_inr)}
          sub={a?.loss_limit_inr != null ? <>halts at −{rupees(a.loss_limit_inr)}</> : snap?.broker_error ? "broker unreachable" : "—"}
        />
        <Stat
          label="Paper P&L today"
          value={<Pnl value={s?.day_pnl ?? 0} />}
          meter={pct(snap?.paper_day_pnl ?? s?.day_pnl, a?.paper_loss_limit_inr)}
          sub={a?.paper_loss_limit_inr != null ? <>halts at −{rupees(a.paper_loss_limit_inr)}</> : <>realized {rupees(s?.realized_pnl ?? 0)}</>}
        />
        <Stat label="Open positions" value={s?.open_positions ?? 0}
              sub={`${s?.trades_today ?? 0} ${s?.trades_today === 1 ? "trade" : "trades"} today`} />
        <Stat
          label="Decisions today"
          value={s?.decisions ?? 0}
          sub={`${s?.filled ?? 0} filled · ${(s?.vetoed ?? 0) + (s?.blocked ?? 0)} not taken`}
        />
        <Stat
          label="Trading"
          plain
          value={
            <span className={cn(halted || !s?.trading_enabled ? "text-pnl-down" : "text-pnl-up")}>
              {halted ? "Halted" : s?.trading_enabled ? "On" : "Off"}
            </span>
          }
          sub={
            <Link to="/config/guard" className="hover:text-foreground">
              guard {a?.guard.enabled ? "armed" : "off"}{snap ? ` · ${timeAgo(snap.taken_at)}` : ""}
            </Link>
          }
        />
      </StatStrip>
      {a?.balance != null && a.paper_capital_inr > a.balance && (
        <p className="mt-2 flex items-center gap-1.5 text-[11px] text-muted-foreground">
          <Info className="size-3 shrink-0" />
          <span>
            Paper desks trade on {rupees(a.paper_capital_inr)}; the real account holds {rupees(a.balance)}. Set desk
            capital to what you would actually trade before going live.
          </span>
        </p>
      )}

      <div className="mt-10">
        <SectionTitle>Desks</SectionTitle>
        {deskStatus.data ? <DeskTable desks={deskStatus.data.filter((d) => d.enabled)} /> : null}
      </div>

      <div className="mt-10">
        <SectionTitle>Open positions</SectionTitle>
        {open.data?.length ? (
          <PositionTable rows={open.data} />
        ) : (
          <p className="border-y border-border py-4 text-sm text-muted-foreground">Flat. Positions appear here as soon as a decision is filled.</p>
        )}
      </div>

      <div className="mt-10">
        <SectionTitle>Today's decisions</SectionTitle>
        {today.data?.length ? (
          <DecisionTable rows={today.data} compact />
        ) : (
          <p className="border-y border-border py-4 text-sm text-muted-foreground">
            No candidates yet today. Desks scan at each bar close; the table above shows when.
          </p>
        )}
      </div>
    </Page>
  );
}

// -------------------------------------------------------------- decisions ---

export function DecisionsPage() {
  const decisions = useDecisions();
  return (
    <Page title="Decisions">
      {decisions.data?.length ? (
        <DecisionTable rows={decisions.data} />
      ) : (
        <EmptyState
          title="No decisions yet"
          body="Every candidate that clears the score threshold becomes a decision, whether it is filled, vetoed by an agent or blocked by the risk gate."
        />
      )}
    </Page>
  );
}

export const OUTCOME_ICON: Record<string, React.ReactNode> = {
  approve: <CircleCheck className="size-4 text-pnl-up" />,
  reduce: <Gauge className="size-4 text-[var(--status-trade-reduced)]" />,
  reject: <CircleX className="size-4 text-pnl-down" />,
  error: <CircleX className="size-4 text-pnl-down" />,
};

export function TimelineItem({ icon, title, meta, children }: { icon: React.ReactNode; title: React.ReactNode; meta?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <li className="relative flex gap-3 pb-6 last:pb-0">
      <span className="absolute top-6 bottom-0 left-[11px] w-px bg-border" aria-hidden />
      <span className="z-10 grid size-6 shrink-0 place-items-center rounded-full bg-muted">{icon}</span>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-2 text-sm">
          <span className="font-medium">{title}</span>
          {meta && <span className="text-xs text-muted-foreground">{meta}</span>}
        </div>
        {children && <div className="mt-2">{children}</div>}
      </div>
    </li>
  );
}

export function VerdictCard({ step, run }: { step: ReviewStep; run?: AgentRun }) {
  const v = run?.verdict as { reasons?: string[]; risks?: string[]; confidence?: number; summary?: string; flags?: string[] } | null | undefined;
  return (
    <div className="rounded-md border border-border p-3 text-sm">
      <div className="mb-2 flex items-center gap-2 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">{step.outcome}</span>
        {step.outcome === "reduce" && <span className="font-mono">× {step.multiplier}</span>}
        {v?.confidence != null && <span>confidence {Math.round(v.confidence * 100)}%</span>}
        {run && (
          <span className="ml-auto font-mono">
            {run.model} · {run.latency_ms ?? "—"} ms · {dollars(run.cost_usd)}
          </span>
        )}
      </div>
      {v?.summary && <p><PrivateText text={v.summary} /></p>}
      {v?.reasons && (
        <ul className="list-disc pl-5">
          {v.reasons.map((r) => (
            <li key={r}><PrivateText text={r} /></li>
          ))}
        </ul>
      )}
      {!v && <p className="text-muted-foreground"><PrivateText text={step.note} /></p>}
      {(v?.risks?.length || v?.flags?.length) ? (
        <p className="mt-2 text-xs text-muted-foreground">Watch: <PrivateText text={(v?.risks ?? v?.flags ?? []).join("; ")} /></p>
      ) : null}
      {run?.error && <p className="mt-2 text-xs text-destructive">{run.error}</p>}
    </div>
  );
}

export function DecisionDetailPage() {
  const { id = "" } = useParams();
  const q = useDecision(id);
  const agents = useConfigList<{ name: string }>("agent");
  const names = new Map(agents.data?.map((a) => [a.key, a.data.name]));

  if (q.isError) return <Page title="Decision"><EmptyState title="Decision not found" body={`No decision ${id}.`} /></Page>;
  const d = q.data;
  if (!d) return <Page title="Decision"><p className="text-sm text-muted-foreground">Loading…</p></Page>;
  const runs = new Map(d.agent_runs.map((r) => [r.id, r]));
  const steps = d.review.steps ?? [];
  const p = d.position;
  const cost = d.agent_runs.reduce((s, r) => s + r.cost_usd, 0);
  const regime = (d.features.regime ?? {}) as Record<string, unknown>;
  const crypto = d.exchange === "CRYPTO";
  const f = d.features as Record<string, number | string | undefined>;
  const coins = (lots: number | null | undefined) =>
    crypto && f.lot_size ? ` (${+((lots ?? 0) * Number(f.lot_size)).toFixed(6)} ${d.symbol.replace(/USDFUT$/, "")})` : "";

  return (
    <Page title={`${d.symbol} · ${setupLabel(d.setup)}`}>
      <div className="grid grid-cols-1 gap-10 xl:grid-cols-[1fr_20rem]">
        <ol className="max-w-3xl">
          <TimelineItem
            icon={<Bot className="size-3.5 text-muted-foreground" />}
            title={crypto
              ? <>{setupLabel(d.setup)} rule signalled <Side side={d.side} /> {d.proposed_qty} lots{coins(d.proposed_qty)} @ {price(d.entry)} USDT</>
              : <>Scanner proposed <Side side={d.side} /> {d.proposed_qty} @ {price(d.entry)}</>}
            meta={new Date(d.created_at).toLocaleString("en-IN", { hour12: false })}
          >
            {crypto ? (
              <p className="text-sm text-muted-foreground">
                {String(f.reason ?? "")} on the {String(f.timeframe ?? "4h")} bar that closed at {price(Number(f.signal_close))}.
                Stop {price(d.stop)} USDT ({`${f.atr != null ? `ATR ${price(Number(f.atr))}` : ""}`}); no fixed target: the trade
                runs until the rule's exit signal or the stop. Prices are in USDT; P&L is converted at ₹{String(f.usdt_inr)} per USDT.
              </p>
            ) : (
              <p className="text-sm text-muted-foreground">
                Score <span className="font-mono text-foreground">{d.score}</span> (setup {d.score_parts.setup}, regime{" "}
                {d.score_parts.regime}, higher timeframe {d.score_parts.htf}). Stop {price(d.stop)}, target {price(d.target)}.
                Regime: {String(regime.regime ?? "unknown")}.
              </p>
            )}
          </TimelineItem>

          {steps.map((s, i) => (
            <TimelineItem
              key={`${s.purpose}-${i}`}
              icon={OUTCOME_ICON[s.outcome] ?? <ShieldCheck className="size-3.5 text-muted-foreground" />}
              title={s.agent_key ? names.get(s.agent_key) ?? s.agent_key : "Deterministic rule"}
              meta={s.purpose.replaceAll("_", " ")}
            >
              <VerdictCard step={s} run={s.run_id ? runs.get(s.run_id) : undefined} />
            </TimelineItem>
          ))}

          {d.gate && (
            <TimelineItem
              icon={d.gate.action === "block" ? <ShieldX className="size-4 text-pnl-down" /> : <ShieldCheck className="size-4 text-pnl-up" />}
              title={crypto ? `Sizing: ${d.gate.action === "block" ? "not taken" : "taken"}` : `Risk gate: ${d.gate.action}`}
              meta={d.gate.action === "block" ? undefined : `qty ${d.gate.qty}`}
            >
              {d.gate.reasons.length > 0 && <p className="text-sm text-muted-foreground"><PrivateText text={d.gate.reasons.join(". ")} /></p>}
              <div className="mt-2 flex flex-wrap gap-1.5">
                {Object.entries(d.gate.checks).map(([k, ok]) => (
                  <span key={k} className={cn("rounded border px-1.5 py-0.5 font-mono text-[10px]", ok ? "border-border text-muted-foreground" : "border-destructive/50 text-destructive")}>
                    {ok ? "✓" : "✗"} {k}
                  </span>
                ))}
              </div>
            </TimelineItem>
          )}

          {p && (
            <TimelineItem icon={<Wallet className="size-3.5 text-muted-foreground" />} title={`Filled ${p.qty}${crypto ? ` lots${coins(p.qty)}` : ""} @ ${price(p.entry_price)}${crypto ? " USDT (paper)" : ""}`} meta={new Date(p.opened_at).toLocaleString("en-IN", { hour12: false })} />
          )}
          {d.partials?.map((x) => (
            <TimelineItem
              key={x.id}
              icon={<StatusDot reason="target" />}
              title={<>Booked {x.qty} @ {price(x.exit_price)} · <Pnl value={x.net_pnl} /></>}
              meta={x.closed_at ? new Date(x.closed_at).toLocaleTimeString("en-IN", { hour12: false }) : ""}
            >
              <p className="text-sm text-muted-foreground">Partial exit; the stop on the rest moves with the trade.</p>
            </TimelineItem>
          ))}
          {p?.closed_at && (
            <TimelineItem
              icon={<StatusDot reason={p.exit_reason} />}
              title={<>Exit {p.exit_reason === "signal" ? "on the rule (trend over)" : p.exit_reason?.replace("_", " ")} @ {price(p.exit_price)} · <Pnl value={p.net_pnl} /></>}
              meta={new Date(p.closed_at).toLocaleString("en-IN", { hour12: false })}
            >
              <p className="text-sm text-muted-foreground">
                Gross <Pnl value={p.gross_pnl} /> − {crypto ? "exchange fees" : "charges"} <Private>{price(p.charges)}</Private>
              </p>
            </TimelineItem>
          )}
          {!p && d.status !== "filled" && (
            <TimelineItem icon={<CircleX className="size-4 text-muted-foreground" />} title={<StatusBadge status={d.status} />} meta="no position opened" />
          )}
        </ol>

        <aside className="flex flex-col gap-6 text-sm">
          <Props title="Decision" rows={[
            ["Status", <StatusBadge key="s" status={d.status} />],
            ["Desk", <Link key="d" to={deskHref(d.desk_key)} className="hover:underline">{crypto ? "Crypto desk" : d.desk_key}</Link>],
            ...(crypto ? [["Chart", <Link key="c" to={`/charts?symbol=${d.symbol}&exchange=CRYPTO&interval=4h`} className="hover:underline">4h chart →</Link>] as [string, React.ReactNode]] : []),
            ...(d.scan_run_id ? [["Scan", <Link key="sc" to={`/scans/${d.scan_run_id}`} className="hover:underline">timeline →</Link>] as [string, React.ReactNode]] : []),
            ["Review mode", d.review.mode ?? "—"],
            ["Final qty", String(d.final_qty ?? 0)],
            ["LLM cost", dollars(cost)],
          ]} />
          <Props title="Features" rows={featureRows(d.features).map(([k, v]) => [k, isMoneyKey(k) ? <Private key={k}>{v}</Private> : v])} />
          <Props title="Config versions" rows={Object.entries(d.config_versions).map(([k, v]) => [k, `v${v}`])} />
          <Props title="IDs" rows={[["decision", d.id.slice(0, 8)], ["scan", d.scan_run_id?.slice(0, 8) ?? "—"], ...d.agent_runs.map((r) => [`run:${r.agent_key}`, r.id.slice(0, 8)] as [string, string])]} />
        </aside>
      </div>
    </Page>
  );
}

function StatusDot({ reason }: { reason: string | null }) {
  const token = reason === "target" || reason === "trail" ? "--status-trade-target"
    : reason === "stop" ? "--status-trade-stopped" : "--status-trade-squared_off";
  return <span className="size-2.5 rounded-full" style={{ background: `var(${token})` }} />;
}

function Props({ title, rows }: { title: string; rows: [string, React.ReactNode][] }) {
  return (
    <div>
      <div className="mb-2 font-mono text-[10px] tracking-widest text-muted-foreground uppercase">{title}</div>
      <dl className="flex flex-col gap-1.5">
        {rows.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-3">
            <dt className="truncate text-muted-foreground">{k}</dt>
            <dd className="truncate text-right font-mono text-xs">{v}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

// -------------------------------------------------------------- positions ---

export function PositionsPage() {
  const open = usePositions("open");
  const closed = usePositions("closed");
  const net = (closed.data ?? []).reduce((s, p) => s + (p.net_pnl ?? 0), 0);
  return (
    <Page title="Positions">
      <SectionTitle>Open</SectionTitle>
      <div className="mb-10">
        {open.data?.length ? <PositionTable rows={open.data} /> : <EmptyState title="Flat" body="No open paper positions." />}
      </div>
      <SectionTitle>Closed</SectionTitle>
      {closed.data?.length ? (
        <>
          <p className="mb-3 text-sm text-muted-foreground">
            {closed.data.length} trades · net <Pnl value={net} />
          </p>
          <PositionTable rows={closed.data} />
        </>
      ) : (
        <EmptyState title="No closed trades yet" body="Closed paper trades with gross P&L, charges and net P&L appear here." />
      )}
    </Page>
  );
}

// --------------------------------------------------------------- routines ---

function LatestChains() {
  const q = useLatestChains();
  const chains = q.data?.chains ?? [];
  if (!chains.length) return null;
  return (
    <div className="mb-8">
      <p className="mb-2 text-xs text-muted-foreground">
        Latest option-chain snapshots ({q.data?.snapshots_today ?? 0} today, every 15 minutes during NSE hours). Each holds
        every recorded strike's price, bid/ask, open interest, IV and Greeks for options backtests and the options desk.
      </p>
      <div className="table-scroll"><table className="w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
            <th className="py-2 font-medium">Underlying</th>
            <th className="font-medium">Expiry</th>
            <th className="text-right font-medium">Spot</th>
            <th className="text-right font-medium">ATM</th>
            <th className="text-right font-medium">ATM call / put</th>
            <th className="text-right font-medium">ATM IV</th>
            <th className="text-right font-medium">PCR (OI)</th>
            <th className="text-right font-medium">Max call OI</th>
            <th className="text-right font-medium">Max put OI</th>
            <th className="text-right font-medium">Taken</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {chains.map((c) => (
            <tr key={c.underlying}>
              <td className="py-2 font-mono">{c.underlying}</td>
              <td className="text-xs text-muted-foreground">{c.expiry} · {c.strikes} strikes</td>
              <td className="text-right font-mono tabular-nums">{price(c.underlying_ltp)}</td>
              <td className="text-right font-mono tabular-nums">{c.atm_strike}</td>
              <td className="text-right font-mono tabular-nums">{price(c.atm_ce_ltp)} / {price(c.atm_pe_ltp)}</td>
              <td className="text-right font-mono tabular-nums">{c.atm_ce_iv?.toFixed(1)}%</td>
              <td className="text-right font-mono tabular-nums">{c.pcr_oi ?? "—"}</td>
              <td className="text-right font-mono tabular-nums">{c.max_call_oi_strike}</td>
              <td className="text-right font-mono tabular-nums">{c.max_put_oi_strike}</td>
              <td className="text-right text-xs text-muted-foreground">{timeAgo(c.taken_at)}</td>
            </tr>
          ))}
        </tbody>
      </table></div>
    </div>
  );
}

function RecorderRuns() {
  const runs = useRecorderRuns();
  if (!runs.data?.length) {
    return (
      <p className="border-y border-border py-4 text-sm text-muted-foreground">
        Nothing recorded yet. Option and futures candles are recorded every weekday evening (Settings → Data recorder),
        because expired contracts disappear from the broker.
      </p>
    );
  }
  return (
    <div className="table-scroll"><table className="w-full text-sm">
      <thead>
        <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
          <th className="py-2 font-medium">Started</th>
          <th className="font-medium">Run</th>
          <th className="font-medium">Recorded</th>
          <th className="pl-4 font-medium">Result</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-border">
        {runs.data.map((r) => (
          <tr key={r.id}>
            <td className="py-2 font-mono text-xs text-muted-foreground">{new Date(r.started_at).toLocaleString("en-IN", { hour12: false })}</td>
            <td className="text-xs">{r.kind === "eod" ? "End of day: candles + chains" : "Option-chain snapshot"}</td>
            <td className="text-xs">
              {r.kind === "eod"
                ? `${r.contracts} contracts · ${r.bars.toLocaleString("en-IN")} bars · ${r.snapshots} chains`
                : `${r.snapshots} ${r.snapshots === 1 ? "chain" : "chains"} (all strikes: price, OI, IV, Greeks)`}
            </td>
            <td className="max-w-md truncate pl-4 text-xs" title={r.first_error ?? undefined}>
              {!r.finished_at ? (
                "running"
              ) : r.errors ? (
                <span className="text-destructive">{r.cause ?? `${r.errors} errors · ${r.first_error}`}</span>
              ) : r.kind === "eod" && r.bars === 0 && r.contracts > 0 ? (
                <span className="text-destructive">No candles recorded</span>
              ) : (
                "ok"
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table></div>
  );
}

export function RoutinesPage() {
  const scans = useScans();
  return (
    <Page title="Routines" actions={<Link to="/config/routines" className="text-sm text-muted-foreground hover:text-foreground">Edit schedules</Link>}>
      <SectionTitle>Data recorder</SectionTitle>
      <div className="mb-10">
        <LatestChains />
        <RecorderRuns />
      </div>
      <SectionTitle>Scanner runs</SectionTitle>
      {scans.data?.length ? (
        <div className="table-scroll"><table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
              <th className="py-2 font-medium">Started</th>
              <th className="font-medium">Desk</th>
              <th className="font-medium">Mode</th>
              <th className="text-right font-medium">Symbols</th>
              <th className="text-right font-medium">Candidates</th>
              <th className="pl-4 font-medium">Result</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {scans.data.map((s) => (
              <tr key={s.id}>
                <td className="py-2 font-mono text-xs text-muted-foreground">
                  <Link to={`/scans/${s.id}`} className="hover:text-foreground hover:underline">
                    {new Date(s.started_at).toLocaleString("en-IN", { hour12: false })}
                  </Link>
                </td>
                <td>{s.desk_key}</td>
                <td className="text-xs text-muted-foreground">{s.mode}</td>
                <td className="text-right font-mono">{s.symbols}</td>
                <td className="text-right font-mono">{s.candidates}</td>
                <td className="max-w-md truncate pl-4 text-xs">
                  {s.error ? <span className="text-destructive">{s.error}</span> : s.finished_at ? "ok" : "running"}
                  {s.has_trace && <Link to={`/scans/${s.id}`} className="ml-2 text-muted-foreground hover:text-foreground">timeline →</Link>}
                </td>
              </tr>
            ))}
          </tbody>
        </table></div>
      ) : (
        <EmptyState title="No scans yet" body="Start the runner (uv run python -m orion.firm.runner) or use “Scan now” on the Floor." />
      )}
    </Page>
  );
}

// ------------------------------------------------------------------ costs ---

export function CostsPage() {
  const costs = useCosts();
  const status = useFirmStatus();
  const agents = useConfigList<{ name: string; llm_budget_monthly_usd: number }>("agent");
  const c = costs.data;
  const spentBy = new Map<string, number>();
  c?.by_agent.forEach((a) => spentBy.set(a.agent_key, (spentBy.get(a.agent_key) ?? 0) + a.cost_usd));
  return (
    <Page title="Costs">
      <p className="mb-6 text-sm text-muted-foreground">
        Month to date: <span className="font-mono text-foreground">{dollars(c?.month_total_usd ?? 0)}</span> of{" "}
        <span className="font-mono">{dollars(status.data?.llm_budget_usd ?? 0)}</span> firm budget. At the limit the firm
        falls back to deterministic-only mode (Settings → Firm).
      </p>
      <SectionTitle>Budget by agent</SectionTitle>
      <div className="table-scroll"><table className="mb-10 w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
            <th className="py-2 font-medium">Agent</th>
            <th className="text-right font-medium">Spent</th>
            <th className="text-right font-medium">Budget</th>
            <th className="w-1/3 pl-6 font-medium">Used</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {agents.data?.map((a) => {
            const spent = spentBy.get(a.key) ?? 0;
            const budget = a.data.llm_budget_monthly_usd;
            const pct = budget > 0 ? Math.min(100, (spent / budget) * 100) : 0;
            return (
              <tr key={a.key}>
                <td className="py-2"><Link to={`/agents/${a.key}`} className="hover:underline">{a.data.name}</Link></td>
                <td className="text-right font-mono">{dollars(spent)}</td>
                <td className="text-right font-mono text-muted-foreground">{budget > 0 ? dollars(budget) : "unlimited"}</td>
                <td className="pl-6">
                  <div className="h-1.5 w-full rounded-full bg-muted">
                    <div className="h-1.5 rounded-full" style={{ width: `${pct}%`, background: pct >= 80 ? "var(--chart-pnl-down)" : "var(--orion-accent)" }} />
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table></div>
      <SectionTitle>By model this month</SectionTitle>
      {c?.by_agent.length ? (
        <>
        <ul className="divide-y divide-border border-y border-border md:hidden">
          {c.by_agent.map((a) => (
            <li key={`${a.agent_key}-${a.model}`} className="flex items-start gap-3 py-2.5">
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm">{agents.data?.find((x) => x.key === a.agent_key)?.data.name ?? a.agent_key}</span>
                <span className="block truncate font-mono text-xs text-muted-foreground">{a.model}</span>
                <span className="block text-xs text-muted-foreground">
                  {a.input_tokens.toLocaleString()} tokens in, {a.output_tokens.toLocaleString()} out
                </span>
              </span>
              <span className="shrink-0 text-right">
                <span className="block font-mono text-sm">{dollars(a.cost_usd)}</span>
                <span className="block text-xs text-muted-foreground">{a.runs} runs{a.failed > 0 && `, ${a.failed} failed`}</span>
              </span>
            </li>
          ))}
        </ul>
        <div className="table-scroll hidden md:block"><table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
              <th className="py-2 font-medium">Agent</th>
              <th className="font-medium">Model</th>
              <th className="text-right font-medium">Runs</th>
              <th className="text-right font-medium">Failed</th>
              <th className="text-right font-medium">Tokens in / out</th>
              <th className="text-right font-medium">Cost</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {c.by_agent.map((a) => (
              <tr key={`${a.agent_key}-${a.model}`}>
                <td className="py-2">{a.agent_key}</td>
                <td className="font-mono text-xs">{a.model}</td>
                <td className="text-right font-mono">{a.runs}</td>
                <td className="text-right font-mono">{a.failed}</td>
                <td className="text-right font-mono text-xs">{a.input_tokens.toLocaleString()} / {a.output_tokens.toLocaleString()}</td>
                <td className="text-right font-mono">{dollars(a.cost_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table></div>
        </>
      ) : (
        <EmptyState title="No LLM spend this month" body="Agent runs appear here with their tokens and cost." />
      )}
    </Page>
  );
}

// ------------------------------------------------------------- strategies ---

export function StrategiesPage() {
  const kinds = useKinds();
  const setups = kinds.data?.filter((k) => k.group === "setups") ?? [];
  return (
    <Page title="Strategies">
      <p className="mb-6 max-w-2xl text-sm text-muted-foreground">
        Setup detectors propose trades; they never trade. Each candidate is scored (Config → Scoring), reviewed by the
        desk's agents, and checked by the risk gate. Desks choose which setups they run.
      </p>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {setups.map((k) => (
          <Link key={k.kind} to={`/config/${k.kind}`} className="flex flex-col gap-1 border border-border p-4 hover:border-orion-accent">
            <span className="text-sm font-medium">{k.title}</span>
            <span className="text-xs text-muted-foreground">{k.description}</span>
            <span className="mt-1 font-mono text-[10px] text-muted-foreground">{Object.keys(k.schema.properties ?? {}).length} parameters</span>
          </Link>
        ))}
        <Link to="/config/scoring" className="flex flex-col gap-1 border border-dashed border-border p-4 hover:border-orion-accent">
          <span className="text-sm font-medium">Scoring</span>
          <span className="text-xs text-muted-foreground">Weights, thresholds, CIO escalation and agent policy.</span>
        </Link>
      </div>
    </Page>
  );
}


/** Feature rows for the decision sidebar: nested objects (e.g. the chosen option's chain metrics) are
 * flattened to "chain.theta_pct_day" rows instead of rendering as "[object Object]". */
export function featureRows(features: Record<string, unknown>): [string, string][] {
  const rows: [string, string][] = [];
  const walk = (prefix: string, value: unknown) => {
    if (value !== null && typeof value === "object" && !Array.isArray(value)) {
      for (const [k, v] of Object.entries(value)) walk(prefix ? `${prefix}.${k}` : k, v);
    } else {
      rows.push([prefix, Array.isArray(value) ? value.join(", ") : String(value)]);
    }
  };
  for (const [k, v] of Object.entries(features)) if (k !== "regime") walk(k, v);
  return rows;
}
