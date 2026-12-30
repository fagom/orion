import {
  Brain,
  CircleCheck,
  CircleSlash,
  Crosshair,
  Crown,
  LogOut,
  Radar,
  ScanSearch,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { AgentStatus, DeskStatus, Journey, LiveEvent, Station } from "@/api/client";
import { Countdown, statusLabel, useNow } from "@/components/trading/Presence";
import { setupLabel } from "@/components/trading/bits";
import { PrivateText, rupees } from "@/components/trading/Private";
import { useAmountsHidden } from "@/lib/privacy";
import { cn, timeAgo } from "@/lib/utils";

// ------------------------------------------------------------ vocabulary ---

export const STATIONS: { key: Station; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { key: "scanner", label: "Scanner", icon: ScanSearch },
  { key: "strategist", label: "Strike pick", icon: Crosshair },
  { key: "analyst", label: "Desk analyst", icon: Brain },
  { key: "cio", label: "CIO", icon: Crown },
  { key: "gate", label: "Risk gate", icon: ShieldCheck },
  { key: "fill", label: "Paper fill", icon: CircleCheck },
];

type Tone = "good" | "bad" | "warn" | "info" | "muted";

const TONE_TEXT: Record<Tone, string> = {
  good: "text-[var(--chart-filled)]",
  bad: "text-[var(--chart-vetoed)]",
  warn: "text-[var(--chart-blocked)]",
  info: "text-[var(--status-agent-running)]",
  muted: "text-muted-foreground",
};
const TONE_BG: Record<Tone, string> = {
  good: "bg-[var(--chart-filled)]",
  bad: "bg-[var(--chart-vetoed)]",
  warn: "bg-[var(--chart-blocked)]",
  info: "bg-[var(--status-agent-running)]",
  muted: "bg-muted-foreground/50",
};

export function toneOf(outcome: string | null | undefined): Tone {
  switch (outcome) {
    case "approve":
    case "allow":
    case "buy":
    case "filled":
    case "win":
    case "propose":
      return "good";
    case "reject":
    case "skip":
    case "loss":
    case "error":
    case "vetoed":
      return "bad";
    case "block":
    case "blocked":
    case "reduce":
      return "warn";
    case "quiet":
    case "expired":
      return "muted";
    default:
      return "info";
  }
}

const OUTCOME_LABEL: Record<string, string> = {
  approve: "approved", reject: "rejected", reduce: "reduced", buy: "picked", skip: "skipped", allow: "allowed",
  block: "blocked", filled: "filled", win: "profit", loss: "loss", propose: "proposed", note: "wrote",
  error: "failed", quiet: "quiet", info: "found", deterministic: "rule",
};

function OutcomeChip({ outcome }: { outcome: string }) {
  const t = toneOf(outcome);
  return (
    <span className={cn("rounded-sm border px-1.5 py-px font-mono text-[10px] uppercase tracking-wide",
      TONE_TEXT[t], "border-current/30")}>
      {OUTCOME_LABEL[outcome] ?? outcome}
    </span>
  );
}

// ---------------------------------------------------------------- hooks ---

/** Ids that appeared after the first render (so a page load doesn't replay history). Fresh for `ttlMs`. */
export function useFreshIds(ids: string[], ttlMs = 9000): Set<string> {
  const seen = useRef<Set<string> | null>(null);
  const [fresh, setFresh] = useState<Map<string, number>>(new Map());
  const key = ids.join("|");
  useEffect(() => {
    if (!ids.length) return;
    if (seen.current === null) {
      seen.current = new Set(ids);
      return;
    }
    const added = ids.filter((id) => !seen.current!.has(id));
    if (!added.length) return;
    added.forEach((id) => seen.current!.add(id));
    const now = Date.now();
    setFresh((m) => new Map([...m, ...added.map((id) => [id, now] as const)]));
    const t = setTimeout(() => {
      setFresh((m) => new Map([...m].filter(([, at]) => Date.now() - at < ttlMs)));
    }, ttlMs + 50);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return useMemo(() => new Set(fresh.keys()), [fresh]);
}

/** Types `text` out when `run` is true (about 40 characters a second, at most 3 s); otherwise shows it whole. */
export function Typewriter({ text, run, className }: { text: string; run: boolean; className?: string }) {
  const [n, setN] = useState(run ? 0 : text.length);
  useEffect(() => {
    if (!run) {
      setN(text.length);
      return;
    }
    setN(0);
    const step = Math.max(1, Math.ceil(text.length / 120));
    const id = setInterval(() => {
      setN((v) => {
        if (v + step >= text.length) {
          clearInterval(id);
          return text.length;
        }
        return v + step;
      });
    }, 25);
    return () => clearInterval(id);
  }, [text, run]);
  return <span className={cn(className, n < text.length && "live-caret")}><PrivateText text={text} upTo={n} /></span>;
}

function Thinking() {
  return (
    <span className="live-thinking inline-flex gap-0.5" aria-label="thinking">
      <span>•</span><span>•</span><span>•</span>
    </span>
  );
}

function clock(iso: string) {
  return new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}

// -------------------------------------------------------------- pipeline ---

const RESULT: Record<Journey["result"], { tone: Tone; icon: React.ComponentType<{ className?: string }>; label: string }> = {
  filled: { tone: "good", icon: CircleCheck, label: "Filled" },
  vetoed: { tone: "bad", icon: X, label: "Rejected" },
  blocked: { tone: "warn", icon: ShieldAlert, label: "Blocked" },
  pending: { tone: "info", icon: Sparkles, label: "In review" },
  error: { tone: "bad", icon: TriangleAlert, label: "Error" },
  expired: { tone: "muted", icon: CircleSlash, label: "Expired" },
};

const pct = (i: number) => ((i + 0.5) / STATIONS.length) * 100;
const STEP_MS = 420;
/** Phones: the decision's name sits above its track, so the stations get the full width. */
const laneCols = (compact: boolean) =>
  compact ? "grid-cols-1 md:grid-cols-[7rem_minmax(0,1fr)]" : "grid-cols-1 md:grid-cols-[11rem_minmax(0,1fr)]";

/** Each decision as a lane through the stations; new (or replayed) ones animate their journey. */
export function PipelineStage({ journeys, fresh, replay, max = 8, compact = false }: {
  journeys: Journey[];
  fresh: Set<string>;
  replay?: string | null;
  max?: number;
  compact?: boolean;
}) {
  const lanes = journeys.slice(0, max);
  // Play the newest decision once when the stage first has data, so the page shows how a trade flows.
  const intro = useRef<string | null>(null);
  if (intro.current === null && journeys[0]) intro.current = journeys[0].id;
  const reached = (s: Station) => journeys.filter((j) => j.stations.some((x) => x.station === s)).length;
  const stoppedAt = (s: Station) => journeys.filter((j) => j.end === s && j.result !== "filled" && j.result !== "pending").length;

  return (
    <div className="border border-border">
      <div className={cn("grid border-b border-border", laneCols(compact))}>
        <div className="hidden items-end px-3 py-2 text-[11px] uppercase md:flex tracking-wider text-muted-foreground">Decision</div>
        <div className="grid" style={{ gridTemplateColumns: `repeat(${STATIONS.length}, minmax(0, 1fr))` }}>
          {STATIONS.map(({ key, label, icon: Icon }) => (
            <div key={key} className="flex flex-col items-center gap-0.5 px-1 py-2 text-center">
              <Icon className="size-4 text-muted-foreground" />
              <span className="text-[11px] leading-tight">{label}</span>
              {!compact && (
                <span className="font-mono text-[10px] text-muted-foreground">
                  {reached(key)}
                  {stoppedAt(key) > 0 && <span className="text-[var(--chart-vetoed)]"> · {stoppedAt(key)}✕</span>}
                </span>
              )}
            </div>
          ))}
        </div>
      </div>
      {lanes.length === 0 && (
        <p className="px-3 py-6 text-center text-sm text-muted-foreground">
          No decisions in this window yet. When a desk's scanner finds a setup, it travels across here.
        </p>
      )}
      {lanes.map((j) => (
        <Lane key={`${j.id}:${replay === j.id ? "replay" : "static"}`} j={j} animate={fresh.has(j.id) || replay === j.id || intro.current === j.id}
              compact={compact} />
      ))}
    </div>
  );
}

function Lane({ j, animate, compact }: { j: Journey; animate: boolean; compact: boolean }) {
  const hidden = useAmountsHidden();
  const r = RESULT[j.result];
  const endIdx = STATIONS.findIndex((s) => s.key === j.end);
  const trackMs = Math.max(1, endIdx) * STEP_MS;
  const from = pct(0);
  const to = pct(endIdx);
  const label = j.instrument === "options" && j.underlying ? j.underlying : j.symbol;
  const ResultIcon = r.icon;
  return (
    <Link
      to={`/decisions/${j.id}`}
      className={cn("grid items-center border-b border-border last:border-b-0 hover:bg-muted/40", laneCols(compact), animate && "live-slide-in")}
    >
      <div className="min-w-0 px-3 pt-2.5 md:py-2">
        <div className="flex items-center gap-1.5">
          <span className={cn("font-mono text-[10px]", j.side === "BUY" ? "text-pnl-up" : "text-pnl-down")}>{j.side}</span>
          <span className="truncate text-sm">{label}</span>
          <span className={cn("ml-auto shrink-0 pl-2 text-xs md:hidden", TONE_TEXT[r.tone])}>{r.label}</span>
        </div>
        {!compact && (
          <div className="truncate text-[11px] text-muted-foreground">
            {clock(j.at).slice(0, 5)} · {j.desk} · {setupLabel(j.setup)}
          </div>
        )}
      </div>
      <div className="relative h-11 md:h-10" style={{ ["--track-ms" as string]: `${trackMs}ms` }}>
        <div className="absolute top-1/2 h-px bg-border" style={{ left: `${from}%`, right: `${100 - pct(STATIONS.length - 1)}%` }} />
        <div
          className={cn("absolute top-1/2 h-0.5 -translate-y-px", TONE_BG[r.tone], animate && "live-track",
            j.result === "pending" && "animate-pulse")}
          style={{ left: `${from}%`, width: `${to - from}%` }}
        />
        {animate && (
          <span
            className={cn("live-comet absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full shadow-[0_0_12px_3px]",
              TONE_BG[r.tone], TONE_TEXT[r.tone])}
            style={{ marginLeft: `${from}%`, ["--comet-to" as string]: `${to - from}%`, color: "currentColor" }}
          />
        )}
        {j.stations.map((s) => {
          const i = STATIONS.findIndex((x) => x.key === s.station);
          const last = s.station === j.end;
          const t = last ? r.tone : toneOf(s.outcome);
          return (
            <span
              key={s.station}
              title={[STATIONS[i]?.label, s.outcome, hidden ? null : s.note].filter(Boolean).join(" · ")}
              className={cn("absolute top-1/2 -translate-x-1/2 -translate-y-1/2", animate && "live-pop")}
              style={{ left: `${pct(i)}%`, animationDelay: animate ? `${i * STEP_MS}ms` : undefined }}
            >
              {last ? (
                <span className={cn("grid size-6 place-items-center rounded-full border border-current bg-background",
                  TONE_TEXT[t], j.result === "pending" && "live-ring", animate && j.result !== "filled" && "live-shake")}>
                  <ResultIcon className="size-3.5" />
                </span>
              ) : (
                <span className={cn("block size-2.5 rounded-full ring-2 ring-background", TONE_BG[t])} />
              )}
            </span>
          );
        })}
        {!compact && (
          <span className={cn("absolute right-2 top-1/2 hidden -translate-y-1/2 font-mono text-[10px] uppercase md:block", TONE_TEXT[r.tone])}>
            {endIdx < STATIONS.length - 1 && r.label}
          </span>
        )}
      </div>
    </Link>
  );
}

// ---------------------------------------------------------------- agents ---

/** Agents as live cards: a pulsing ring while they think, and their latest verdict typed out when it lands. */
export function AgentBoard({ agents, events, fresh, limit }: {
  agents: AgentStatus[];
  events: LiveEvent[];
  fresh: Set<string>;
  limit?: number;
}) {
  const latest = new Map<string, LiveEvent>();
  for (const e of events) if (e.kind === "agent" && !latest.has(e.actor)) latest.set(e.actor, e);
  const shown = agents
    .filter((a) => a.status !== "disabled")
    .sort((a, b) => Number(b.status === "working") - Number(a.status === "working")
      || Number(latest.has(b.key)) - Number(latest.has(a.key)))
    .slice(0, limit);
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      {shown.map((a) => {
        const e = latest.get(a.key);
        const working = a.status === "working";
        return (
          <div key={a.key} className={cn("flex min-h-36 flex-col border border-border p-3 transition-colors",
            working && "border-[var(--status-agent-running)]/60 bg-[var(--status-agent-running)]/5")}>
            <div className="flex items-center gap-2">
              <span className={cn("grid size-8 shrink-0 place-items-center rounded-full bg-muted font-mono text-xs",
                working ? "live-ring text-[var(--status-agent-running)]" : "text-muted-foreground")}>
                {a.name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase()}
              </span>
              <div className="min-w-0">
                <Link to={`/agents/${a.key}`} className="block truncate text-sm hover:underline">{a.name}</Link>
                <span className="block truncate text-[11px] text-muted-foreground">
                  {working ? (
                    <span className="text-[var(--status-agent-running)]">{a.doing?.doing} <Thinking /></span>
                  ) : (
                    <>
                      {statusLabel(a.status)}
                      {a.next && a.next.includes("T") && <> · next <Countdown to={a.next} /></>}
                    </>
                  )}
                </span>
              </div>
              <span className="ml-auto font-mono text-[10px] text-muted-foreground">{a.runs_today} today</span>
            </div>
            {e ? (
              <div className={cn("relative mt-3 flex-1 rounded-md border border-border bg-muted/30 p-2 text-xs",
                fresh.has(e.id) && "live-slide-in")}>
                <div className="mb-1 flex items-center gap-1.5">
                  <OutcomeChip outcome={e.outcome} />
                  <span className="truncate text-muted-foreground">{e.title}{e.symbol ? ` · ${e.symbol}` : ""}</span>
                  <span className="ml-auto shrink-0 text-[10px] text-muted-foreground">{timeAgo(e.at)}</span>
                </div>
                {e.text && <Typewriter text={e.text} run={fresh.has(e.id)} className="line-clamp-3 leading-snug" />}
              </div>
            ) : (
              <p className="mt-3 flex-1 text-xs text-muted-foreground">{a.note}</p>
            )}
          </div>
        );
      })}
    </div>
  );
}

// ----------------------------------------------------------------- desks ---

const SWEEP = "conic-gradient(from 0deg, transparent 0 75%, color-mix(in oklab, var(--status-agent-running) 60%, transparent))";

function minutesOf(tf: string): number {
  const m = /^(\d+)\s*([mhd])$/i.exec(tf.trim());
  if (!m) return 15;
  return Number(m[1]) * ({ m: 1, h: 60, d: 1440 }[m[2]!.toLowerCase() as "m" | "h" | "d"]);
}

/** When `value` last changed while mounted (null until it does). */
function useChangedAt(value: string | null | undefined): number | null {
  const first = useRef<string | null | undefined>(undefined);
  const [at, setAt] = useState<number | null>(null);
  useEffect(() => {
    if (value == null) return;
    if (first.current === undefined) {
      first.current = value;
      return;
    }
    if (value !== first.current) {
      first.current = value;
      setAt(Date.now());
    }
  }, [value]);
  return at;
}

function DeskCard({ d, lastScan }: { d: DeskStatus; lastScan?: LiveEvent }) {
  const now = useNow(1000);
  const scannedAt = useChangedAt(d.last_scan_at);
  const justScanned = scannedAt != null && now - scannedAt < 8000;
  const scanning = Boolean(d.doing);
  const watching = d.in_session && !scanning;
  const interval = minutesOf(d.timeframe) * 60_000;
  const left = d.next_scan_at ? new Date(d.next_scan_at).getTime() - now : null;
  const progress = d.in_session && left != null && left <= interval ? Math.min(1, Math.max(0, 1 - left / interval)) : 0;
  return (
    <div className={cn("relative flex items-center gap-3 overflow-hidden border border-border p-3 transition-colors",
      (scanning || justScanned) && "border-[var(--status-agent-running)]/60 bg-[var(--status-agent-running)]/5")}>
      <span className="relative grid size-10 shrink-0 place-items-center overflow-hidden rounded-full border border-border">
        {(scanning || watching) && (
          <span className={cn("live-sweep absolute inset-0", watching && "opacity-40")}
                style={{ background: SWEEP, animationDuration: scanning ? "1.2s" : "6s" }} />
        )}
        {justScanned && <span className="live-ping absolute inset-0 rounded-full border border-[var(--status-agent-running)]" />}
        <Radar className={cn("relative size-4", scanning || justScanned ? "text-[var(--status-agent-running)]"
          : watching ? "text-foreground" : "text-muted-foreground")} />
      </span>
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm">{d.name}</div>
        <div className="truncate text-[11px] text-muted-foreground">
          {scanning ? <span className="text-[var(--status-agent-running)]">{d.doing} <Thinking /></span>
            : justScanned ? (
              <span className="live-slide-in text-[var(--status-agent-running)]">
                Scanned {lastScan?.title.replace("Scanned ", "") ?? "the watchlist"} · {lastScan?.text ?? "done"}
              </span>
            )
              : d.in_session ? <>{d.entries_open ? "watching" : "entries closed, managing exits"} · next scan <Countdown to={d.next_scan_at} /></>
                : <>opens {d.session_open}</>}
        </div>
        <div className="truncate font-mono text-[10px] text-muted-foreground">
          {d.scans_today} scans · {d.candidates_today} setups · {d.filled_today} filled
          {d.last_scan_at && <> · last {timeAgo(d.last_scan_at)}</>}
        </div>
      </div>
      {d.in_session && (
        <span className="absolute inset-x-0 bottom-0 h-0.5 bg-[var(--status-agent-running)]/50 transition-[width] duration-1000 ease-linear"
              style={{ width: `${progress * 100}%` }} aria-hidden />
      )}
    </div>
  );
}

/** Desks: a slow radar while in session, a fast one while the scanner runs, a ping when a scan lands, and a bar
 * filling up to the next scan. */
export function DeskStrip({ desks, events = [] }: { desks: DeskStatus[]; events?: LiveEvent[] }) {
  const lastScan = new Map<string, LiveEvent>();
  for (const e of events) if (e.kind === "scan" && e.desk && !lastScan.has(e.desk)) lastScan.set(e.desk, e);
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {desks.filter((d) => d.enabled).map((d) => <DeskCard key={d.desk_key} d={d} lastScan={lastScan.get(d.desk_key)} />)}
    </div>
  );
}

// ------------------------------------------------------------------ feed ---

const KIND_ICON: Record<LiveEvent["kind"], React.ComponentType<{ className?: string }>> = {
  scan: Radar, proposal: ScanSearch, agent: Brain, gate: ShieldCheck, fill: CircleCheck, exit: LogOut,
};

/** Everything that happens, newest first; new items slide in and agent text types itself out. */
export function EventFeed({ events, fresh, limit = 60, hideQuietScans = false }: {
  events: LiveEvent[];
  fresh: Set<string>;
  limit?: number;
  hideQuietScans?: boolean;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const rows = events.filter((e) => !(hideQuietScans && e.kind === "scan" && e.outcome === "quiet")).slice(0, limit);
  if (!rows.length) {
    return <p className="border border-border px-3 py-6 text-center text-sm text-muted-foreground">Quiet. Nothing in this window yet — today's activity starts with the first scan.</p>;
  }
  return (
    <ol className="divide-y divide-border border border-border">
      {rows.map((e) => {
        const Icon = KIND_ICON[e.kind] ?? Sparkles;
        const t = toneOf(e.outcome);
        const more = (e.items?.length ?? 0) > (e.kind === "scan" ? 0 : 1) || (e.risks?.length ?? 0) > 0;
        const isOpen = open === e.id;
        return (
          <li key={e.id} className={cn("px-3 py-2", fresh.has(e.id) && "live-slide-in")}>
            <div className="flex items-start gap-2">
              <span className={cn("mt-0.5 grid size-6 shrink-0 place-items-center rounded-full border border-border", TONE_TEXT[t])}>
                <Icon className="size-3.5" />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-sm">
                  <span className="font-medium">{e.actor_name}</span>
                  <OutcomeChip outcome={e.outcome} />
                  <span className="truncate text-muted-foreground">{e.title}</span>
                  {e.symbol && e.kind === "agent" && <span className="font-mono text-xs">{e.symbol}</span>}
                  {e.value != null && <span className={cn("font-mono text-xs", e.value >= 0 ? "text-pnl-up" : "text-pnl-down")}>{rupees(e.value)}</span>}
                  <span className="ml-auto shrink-0 font-mono text-[10px] text-muted-foreground">{clock(e.at)}</span>
                </div>
                {e.text && (
                  <p className="text-xs leading-snug text-muted-foreground">
                    <Typewriter text={e.text} run={fresh.has(e.id) && e.kind === "agent"} />
                  </p>
                )}
                <div className="mt-0.5 flex gap-3 text-[11px] text-muted-foreground">
                  {e.meta?.model && <span className="font-mono">{e.meta.model}{e.meta.latency_ms ? ` · ${(e.meta.latency_ms / 1000).toFixed(1)}s` : ""}</span>}
                  {more && (
                    <button type="button" className="hover:text-foreground" onClick={() => setOpen(isOpen ? null : e.id)}>
                      {isOpen ? "less" : e.kind === "scan" ? "what it checked" : "all reasons"}
                    </button>
                  )}
                  {e.decision_id && <Link to={`/decisions/${e.decision_id}`} className="hover:text-foreground">decision →</Link>}
                  {e.scan_id && <Link to={`/scans/${e.scan_id}`} className="hover:text-foreground">timeline →</Link>}
                </div>
                {isOpen && (
                  <ul className="mt-1 space-y-0.5 text-xs">
                    {e.items?.map((x, i) => <li key={`r${i}`}>• <PrivateText text={x} /></li>)}
                    {e.risks?.map((x, i) => <li key={`k${i}`} className="text-[var(--chart-blocked)]">⚠ <PrivateText text={x} /></li>)}
                  </ul>
                )}
              </div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

// ---------------------------------------------------------------- counts ---

export function LiveCounts({ journeys, events }: { journeys: Journey[]; events: LiveEvent[] }) {
  const n = (r: Journey["result"]) => journeys.filter((j) => j.result === r).length;
  const runs = events.filter((e) => e.kind === "agent").length;
  const items: [string, number, Tone][] = [
    ["proposed", journeys.length, "info"],
    ["filled", n("filled"), "good"],
    ["rejected", n("vetoed"), "bad"],
    ["blocked", n("blocked"), "warn"],
    ["agent runs", runs, "muted"],
  ];
  return (
    <div className="grid grid-cols-5 divide-x divide-border border border-border">
      {items.map(([label, v, tone]) => (
        <div key={label} className="px-3 py-2">
          <div key={v} className={cn("live-pop font-mono text-xl", TONE_TEXT[tone])}>{v}</div>
          <div className="text-[11px] text-muted-foreground">{label}</div>
        </div>
      ))}
    </div>
  );
}
