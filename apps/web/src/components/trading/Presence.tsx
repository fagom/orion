import { Play } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { type AgentStatusValue, type DeskStatus, useScanNow } from "@/api/client";
import { Button } from "@/components/ui/button";
import { cn, timeAgo } from "@/lib/utils";

const DOT: Record<AgentStatusValue, { cls: string; label: string }> = {
  working: { cls: "bg-[var(--status-agent-running)] animate-pulse", label: "Working" },
  on_duty: { cls: "bg-pnl-up", label: "On duty" },
  scheduled: { cls: "bg-[var(--status-agent-running)]/60", label: "Scheduled" },
  off_duty: { cls: "bg-[var(--status-agent-idle)]", label: "Off duty" },
  unassigned: { cls: "border border-muted-foreground bg-transparent", label: "Unassigned" },
  not_scheduled: { cls: "border border-muted-foreground bg-transparent", label: "Not active yet" },
  disabled: { cls: "bg-[var(--status-agent-disabled)]", label: "Disabled" },
};

export function statusLabel(s: AgentStatusValue) {
  return DOT[s]?.label ?? s;
}

/** One presence vocabulary for agents everywhere (sidebar, dashboard, agent pages). */
export function AgentDot({ status, className }: { status: AgentStatusValue; className?: string }) {
  const d = DOT[status] ?? DOT.off_duty;
  return <span className={cn("inline-block size-2 shrink-0 rounded-full", d.cls, className)} aria-label={d.label} />;
}

export function useNow(intervalMs = 1000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

/** "in 4m 05s" / "in 2h 10m" / "tomorrow 09:30". */
export function Countdown({ to }: { to: string | null }) {
  const now = useNow();
  if (!to) return <span className="text-muted-foreground">—</span>;
  const target = new Date(to);
  const s = Math.round((target.getTime() - now) / 1000);
  if (s <= 0) return <span>due now</span>;
  const sameDay = target.toDateString() === new Date(now).toDateString();
  if (!sameDay) {
    const day = target.toLocaleDateString("en-IN", { weekday: "short" });
    return <span>{day} {target.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false })}</span>;
  }
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return <span className="font-mono">in {h > 0 ? `${h}h ${m}m` : `${m}m ${String(sec).padStart(2, "0")}s`}</span>;
}

function deskState(d: DeskStatus): { label: string; dot: string } {
  if (!d.enabled) return { label: "Disabled", dot: "bg-[var(--status-agent-disabled)]" };
  if (!d.trading_day) return { label: "Holiday", dot: "bg-[var(--status-agent-idle)]" };
  if (d.in_session && d.entries_open) return { label: "Taking entries", dot: "bg-pnl-up" };
  if (d.in_session) return { label: "Entries closed", dot: "bg-[var(--status-trade-reduced)]" };
  return { label: `Opens ${d.session_open}`, dot: "bg-[var(--status-agent-idle)]" };
}

const INSTRUMENT: Record<string, string> = { equity: "Stocks", futures: "Futures", options: "Options" };

function universe(d: DeskStatus) {
  return d.watchlist.length <= 4 ? d.watchlist.join(", ") : `${d.watchlist.length} stocks`;
}

const TH = "py-2 font-medium";

/** One row per desk: what it trades, whether it is live, when it next scans, and what it did today. */
export function DeskTable({ desks }: { desks: DeskStatus[] }) {
  return (
    <div className="table-scroll"><table className="w-full table-fixed text-sm">
      <colgroup>
        <col />
        <col className="w-40" />
        <col className="w-36" />
        <col className="w-20" />
        <col className="w-24" />
        <col className="w-24" />
        <col className="w-20" />
        <col className="w-28" />
      </colgroup>
      <thead>
        <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
          <th className={TH}>Desk</th>
          <th className={TH}>Status</th>
          <th className={TH}>Next scan</th>
          <th className={cn(TH, "text-right")}>Scans</th>
          <th className={cn(TH, "text-right")}>Candidates</th>
          <th className={cn(TH, "text-right")}>Decisions</th>
          <th className={cn(TH, "text-right")}>Filled</th>
          <th className={TH} />
        </tr>
      </thead>
      <tbody className="divide-y divide-border">
        {desks.map((d) => (
          <DeskRow key={d.desk_key} d={d} />
        ))}
      </tbody>
    </table></div>
  );
}

function DeskRow({ d }: { d: DeskStatus }) {
  const scan = useScanNow(d.desk_key);
  const st = deskState(d);
  return (
    <>
      <tr className="align-middle">
        <td className="py-3 pr-4">
          <div className="flex items-center gap-2">
            <Link to={d.page ?? `/desks/${d.desk_key}`} className="truncate font-medium hover:underline">{d.name}</Link>
            <span className="shrink-0 rounded bg-muted px-1.5 font-mono text-[10px] uppercase text-muted-foreground">
              {INSTRUMENT[d.instrument]} · {d.timeframe}
            </span>
          </div>
          <div className="truncate text-xs text-muted-foreground" title={d.watchlist.join(", ")}>
            {universe(d)} · {d.session_open}–{d.session_close} · last entry {d.last_entry}
          </div>
        </td>
        <td>
          <span className="inline-flex items-center gap-2 text-xs">
            <span className={cn("size-1.5 rounded-full", st.dot)} />
            {st.label}
          </span>
        </td>
        <td className="text-xs">
          {d.doing ? (
            <span className="text-[var(--status-agent-running)]">Scanning…</span>
          ) : (
            <Countdown to={d.next_scan_at} />
          )}
        </td>
        <td className="text-right font-mono tabular-nums">{d.scans_today}</td>
        <td className="text-right font-mono tabular-nums">{d.candidates_today}</td>
        <td className="text-right font-mono tabular-nums">{d.decisions_today}</td>
        <td className="text-right font-mono tabular-nums">{d.filled_today}</td>
        <td className="text-right">
{d.external ? (
            <Button size="sm" variant="ghost" asChild title="Reads each bar on its own; open its page to read the last bar now">
              <Link to={d.page ?? "/"}><Play className="size-3.5" /> Open</Link>
            </Button>
          ) : (
                    <Button size="sm" variant="ghost" disabled={scan.isPending || !d.enabled} onClick={() => scan.mutate()}
                  title="Run one scan of this desk now">
            <Play className="size-3.5" /> {scan.isPending ? "Scanning" : "Scan"}
          </Button>
          )}
        </td>
      </tr>
      {(scan.data || scan.error) && (
        <tr>
          <td colSpan={8} className="pb-3 text-xs text-muted-foreground">
            {scan.error ? (
              <span className="text-destructive">{scan.error.message}</span>
            ) : (
              <>
                Manual scan: {scan.data!.candidates} candidates, {scan.data!.decisions.length} decisions
                {scan.data!.errors.length ? ` · ${scan.data!.errors.length} errors (${scan.data!.errors[0]})` : ""}
              </>
            )}
          </td>
        </tr>
      )}
    </>
  );
}

/** Small header pill: is the firm runner alive, and when did it last scan. */
export function RunnerPill({ running, embedded, lastScan, error }: {
  running: boolean | null | undefined; embedded: boolean | undefined; lastScan: string | null | undefined;
  error?: string | null;
}) {
  const ok = running === true || embedded === false;
  return (
    <span className="inline-flex items-center gap-2 rounded-full border border-border px-3 py-1 text-xs" title={error ?? undefined}>
      <span className={cn("size-1.5 rounded-full", error ? "bg-[var(--status-trade-reduced)]" : ok ? "bg-pnl-up" : "bg-pnl-down")} />
      {ok ? "Firm running" : "Firm stopped · ./orion start"}
      {lastScan && <span className="text-muted-foreground">· last scan {timeAgo(lastScan)}</span>}
    </span>
  );
}
