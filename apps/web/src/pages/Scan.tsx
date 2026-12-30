import {
  Activity,
  ChevronLeft,
  ChevronRight,
  Database,
  Funnel,
  Gauge,
  Radar,
  Scale,
  ScanSearch,
  ShieldCheck,
  ShieldX,
  TriangleAlert,
} from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { type ScanDecision, type TraceStep, useConfigList, useScan } from "@/api/client";
import { EmptyState, Page } from "@/components/layout/Layout";
import { price, StatusBadge } from "@/components/trading/bits";
import { dollars, Private, PrivateText } from "@/components/trading/Private";
import { cn } from "@/lib/utils";

import { OUTCOME_ICON, TimelineItem, VerdictCard } from "./Trading";

const KIND_ICON: Record<TraceStep["kind"], React.ComponentType<{ className?: string }>> = {
  context: Radar, fetch: Database, regime: Activity, setup: ScanSearch, filter: Funnel, score: Gauge,
  decision: Scale, error: TriangleAlert,
};

const KIND_ACTOR: Record<TraceStep["kind"], string> = {
  context: "Desk", fetch: "Market data", regime: "Regime", setup: "Scanner", filter: "Filter", score: "Score",
  decision: "Decision", error: "Error",
};

type Tone = "good" | "bad" | "warn" | "muted" | "info";

function toneOf(st: TraceStep): Tone {
  switch (st.outcome) {
    case "hit":
    case "pass":
    case "filled":
      return "good";
    case "error":
    case "vetoed":
      return "bad";
    case "stale":
    case "empty":
    case "blocked":
    case "reject":
      return "warn";
    case "miss":
    case "fail":
    case "ok":
    case "skip":
      return "muted";
    default:
      return "info";
  }
}

const TONE: Record<Tone, string> = {
  good: "text-pnl-up",
  bad: "text-pnl-down",
  warn: "text-[var(--chart-blocked)]",
  muted: "text-muted-foreground",
  info: "text-[var(--status-agent-running)]",
};

const LABEL: Record<string, string> = {
  hit: "setup", miss: "no setup", pass: "passed", fail: "below", ok: "ok", stale: "stale", empty: "empty",
  reject: "filtered", skip: "skipped", info: "info", filled: "filled", vetoed: "vetoed", blocked: "blocked",
  error: "error",
};

function Chip({ st }: { st: TraceStep }) {
  return (
    <span className={cn("rounded-sm border border-current/30 px-1.5 py-px font-mono text-[10px] uppercase tracking-wide", TONE[toneOf(st)])}>
      {LABEL[st.outcome] ?? st.outcome}
    </span>
  );
}

function StepRow({ st, children }: { st: TraceStep; children?: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const Icon = KIND_ICON[st.kind] ?? Radar;
  return (
    <TimelineItem
      icon={<Icon className={cn("size-3.5", TONE[toneOf(st)])} />}
      title={
        <span className="flex flex-wrap items-center gap-1.5">
          <span>{KIND_ACTOR[st.kind] ?? st.kind}</span>
          <Chip st={st} />
        </span>
      }
      meta={<span className="font-mono">+{st.ms} ms</span>}
    >
      <p className="text-sm text-muted-foreground"><PrivateText text={st.text} /></p>
      {st.data && (
        <button type="button" className="mt-1 text-[11px] text-muted-foreground hover:text-foreground" onClick={() => setOpen(!open)}>
          {open ? "hide data" : "data"}
        </button>
      )}
      {open && st.data && (
        <pre className="mt-1 max-h-72 overflow-auto rounded border border-border bg-muted/30 p-2 font-mono text-[11px] leading-snug">
          <Private>{JSON.stringify(st.data, null, 2)}</Private>
        </pre>
      )}
      {children}
    </TimelineItem>
  );
}

/** How the candidate's decision went after the scanner: strategist, analyst, sizing, risk gate, fill. */
function DecisionSteps({ d, names }: { d: ScanDecision; names: Map<string, string> }) {
  const runs = new Map(d.agent_runs.map((r) => [r.id, r]));
  const cost = d.agent_runs.reduce((s, r) => s + r.cost_usd, 0);
  return (
    <div className="mt-3 rounded-md border border-border p-3">
      <div className="mb-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span className="font-mono text-foreground">{d.symbol}</span>
        <StatusBadge status={d.status} />
        <span>score {d.score.toFixed(1)}</span>
        <span>entry {price(d.entry)} · stop {price(d.stop)} · target {price(d.target)}</span>
        {d.agent_runs.length > 0 && <span>{d.agent_runs.length} agent runs · {dollars(cost)}</span>}
        <Link to={`/decisions/${d.id}`} className="ml-auto hover:text-foreground">decision →</Link>
      </div>
      <ol>
        {(d.review?.steps ?? []).map((s, i) => (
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
            title={`Risk gate: ${d.gate.action}`}
            meta={d.gate.action === "block" ? undefined : `qty ${d.gate.qty}`}
          >
            {d.gate.reasons.length > 0 && <p className="text-sm text-muted-foreground"><PrivateText text={d.gate.reasons.join(". ")} /></p>}
          </TimelineItem>
        )}
      </ol>
    </div>
  );
}

export function ScanPage() {
  const { id = "" } = useParams();
  const q = useScan(id);
  const agents = useConfigList<{ name: string }>("agent");
  const names = new Map(agents.data?.map((a) => [a.key, a.data.name]));

  if (q.isError) return <Page title="Scan"><EmptyState title="Scan not found" body={`No scan ${id}.`} /></Page>;
  const s = q.data;
  if (!s) return <Page title="Scan"><p className="text-sm text-muted-foreground">Loading…</p></Page>;

  const started = new Date(s.started_at);
  const took = s.finished_at ? new Date(s.finished_at).getTime() - started.getTime() : null;
  const general = s.trace.filter((st) => !st.symbol);
  const symbols: string[] = [];
  for (const st of s.trace) if (st.symbol && !symbols.includes(st.symbol)) symbols.push(st.symbol);
  const decisions = new Map(s.decisions.map((d) => [d.id, d]));
  const outcomeOf = (sym: string) => {
    const steps = s.trace.filter((st) => st.symbol === sym);
    const dec = steps.find((st) => st.kind === "decision");
    if (dec) return dec;
    return steps.find((st) => st.kind === "error" || (st.kind === "fetch" && st.outcome !== "ok"))
      ?? steps.find((st) => st.kind === "score") ?? steps.filter((st) => st.kind === "setup" || st.kind === "filter").at(-1);
  };

  return (
    <Page
      title={`Scan · ${s.desk_name}`}
      actions={
        <div className="flex items-center gap-1">
          <Link to={s.prev_id ? `/scans/${s.prev_id}` : "#"} aria-disabled={!s.prev_id}
                className={cn("grid size-8 place-items-center rounded border border-border", !s.prev_id && "pointer-events-none opacity-40")}
                title="Previous scan"><ChevronLeft className="size-4" /></Link>
          <Link to={s.next_id ? `/scans/${s.next_id}` : "#"} aria-disabled={!s.next_id}
                className={cn("grid size-8 place-items-center rounded border border-border", !s.next_id && "pointer-events-none opacity-40")}
                title="Next scan"><ChevronRight className="size-4" /></Link>
        </div>
      }
    >
      <p className="mb-6 text-sm text-muted-foreground">
        {started.toLocaleString("en-IN", { hour12: false, timeZone: "Asia/Kolkata" })} IST · {s.symbols} instruments ·{" "}
        {s.candidates} {s.candidates === 1 ? "candidate" : "candidates"} · {s.decisions.length}{" "}
        {s.decisions.length === 1 ? "decision" : "decisions"}{took != null ? ` · took ${(took / 1000).toFixed(1)}s` : ""}
        {s.error && <span className="block text-destructive">{s.error}</span>}
      </p>

      {!s.trace.length ? (
        <EmptyState title="No step-by-step trace for this scan"
                    body="It ran before scan tracing was added, or its trace was cleared after 30 days. Counts above are still accurate." />
      ) : (
        <>
          {general.length > 0 && (
            <ol className="mb-8 max-w-3xl">
              {general.map((st, i) => <StepRow key={`g${i}`} st={st} />)}
            </ol>
          )}
          <div className="grid grid-cols-1 gap-8 2xl:grid-cols-2">
            {symbols.map((sym) => {
              const last = outcomeOf(sym);
              return (
                <section key={sym} className="max-w-3xl">
                  <h2 className="mb-3 flex items-center gap-2 font-mono text-xs font-medium tracking-[var(--tracking-eyebrow)] text-muted-foreground uppercase">
                    {sym}
                    {last && <Chip st={last} />}
                  </h2>
                  <ol>
                    {s.trace.filter((st) => st.symbol === sym).map((st, i) => (
                      <StepRow key={`${sym}${i}`} st={st}>
                        {st.kind === "decision" && st.decision_id && decisions.get(st.decision_id) && (
                          <DecisionSteps d={decisions.get(st.decision_id)!} names={names} />
                        )}
                      </StepRow>
                    ))}
                  </ol>
                </section>
              );
            })}
          </div>
        </>
      )}
    </Page>
  );
}
