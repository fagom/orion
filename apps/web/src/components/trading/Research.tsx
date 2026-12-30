import { Check, Minus, X } from "lucide-react";

import { type Proposal, type ReplayPart, useDecideProposal } from "@/api/client";
import { Button } from "@/components/ui/button";
import { cn, timeAgo } from "@/lib/utils";

import { Pnl } from "./bits";
import { PrivateText } from "./Private";

/** Desk settings the researcher may change, in the words the desk's settings page uses. */
const SETTING: Record<string, { label: string; unit?: string }> = {
  stop_atr: { label: "Stop distance", unit: "ATR" },
  target_r: { label: "Target", unit: "R" },
  breakeven_at_r: { label: "Move stop to entry at", unit: "R" },
  trail_start_r: { label: "Start trailing at", unit: "R" },
  trail_r: { label: "Trail distance", unit: "R" },
  time_stop_bars: { label: "Time stop", unit: "bars" },
  htf_gate: { label: "Require higher-timeframe agreement" },
  day_trend_filter: { label: "Trade with the day" },
  vol_band_filter: { label: "Skip extreme volatility" },
};

const STATUS: Record<Proposal["status"], { label: string; cls: string }> = {
  pending_approval: { label: "Passed, waiting for you", cls: "bg-orion-accent/15 text-orion-accent" },
  approved: { label: "Approved", cls: "bg-pnl-up/15 text-pnl-up" },
  rejected: { label: "Rejected by you", cls: "bg-muted text-muted-foreground" },
  failed_test: { label: "Failed its test", cls: "bg-pnl-down/15 text-pnl-down" },
  not_enough_trades: { label: "Too few trades", cls: "bg-muted text-muted-foreground" },
  invalid: { label: "Not testable", cls: "bg-muted text-muted-foreground" },
  expired: { label: "Expired", cls: "bg-muted text-muted-foreground" },
};

export function changeText(name: string, value: number | boolean | null) {
  const s = SETTING[name] ?? { label: name.replaceAll("_", " ") };
  const v = value === null || value === false ? "off" : value === true ? "on" : `${value}${s.unit ? ` ${s.unit}` : ""}`;
  return `${s.label}: ${v}`;
}

const day = (iso: string) => new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" });

function Row({ label, now, next }: { label: string; now: ReplayPart; next: ReplayPart }) {
  return (
    <tr>
      <td className="py-2 pr-3">{label}</td>
      <td className="pr-3 text-right"><Pnl value={now.net} /><span className="block text-xs text-muted-foreground">{now.trades} trades</span></td>
      <td className="text-right"><Pnl value={next.net} /><span className="block text-xs text-muted-foreground">{next.trades} trades</span></td>
    </tr>
  );
}

/** One proposed desk change: what and why, how it did in the replay against today's settings, and the answer. */
export function ProposalCard({ p }: { p: Proposal }) {
  const decide = useDecideProposal();
  const st = STATUS[p.status];
  const t = p.test;
  return (
    <article className="flex flex-col gap-3 rounded-md border border-border p-4 sm:p-5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <span>Strategy Researcher · {p.desk_key.replaceAll("-", " ")}</span>
        <span className={cn("rounded px-1.5 py-0.5", st.cls)}>{st.label}</span>
        <span className="ml-auto">{timeAgo(p.created_at)}</span>
      </div>
      <h3 className="text-base font-medium">{p.title}</h3>
      {Object.keys(p.changes).length > 0 && (
        <ul className="flex flex-wrap gap-2">
          {Object.entries(p.changes).map(([k, v]) => (
            <li key={k} className="rounded bg-muted px-2 py-1 text-xs">{changeText(k, v)}</li>
          ))}
        </ul>
      )}
      <p className="text-sm leading-relaxed"><PrivateText text={p.rationale} /></p>
      {t.current && t.changed && t.from && t.split && t.to && (
        <div className="grid gap-4 sm:grid-cols-2">
          <table className="w-full self-start text-sm">
            <thead>
              <tr className="border-b border-border text-left text-xs text-muted-foreground">
                <th className="py-1.5 font-medium">Replay, after charges</th>
                <th className="pr-3 text-right font-medium">Now</th>
                <th className="text-right font-medium">Changed</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              <Row label={`From ${day(t.from)}`} now={t.current.early} next={t.changed.early} />
              <Row label={`From ${day(t.split)}`} now={t.current.late} next={t.changed.late} />
            </tbody>
          </table>
          <ul className="flex flex-col gap-1.5 text-sm">
            {(t.checks ?? []).map((c) => (
              <li key={c.label} className="flex items-start gap-2">
                {c.ok ? <Check className="mt-0.5 size-4 shrink-0 text-pnl-up" aria-label="Passed" /> : <X className="mt-0.5 size-4 shrink-0 text-pnl-down" aria-label="Failed" />}
                {c.label}
              </li>
            ))}
            {!t.enough_trades && (
              <li className="flex items-start gap-2 text-muted-foreground"><Minus className="mt-0.5 size-4 shrink-0" />{p.status_reason}</li>
            )}
          </ul>
        </div>
      )}
      {!t.current && p.status_reason && <p className="text-sm text-muted-foreground">{p.status_reason}</p>}
      {p.status === "expired" && t.current && <p className="text-xs text-muted-foreground">{p.status_reason}</p>}
      {p.status === "pending_approval" && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-muted-foreground">Applies from the desk's next scan. You can undo it in the desk's version history.</span>
          <span className="ml-auto flex gap-2">
            <Button size="sm" variant="ghost" disabled={decide.isPending} onClick={() => decide.mutate({ id: p.id, approve: false })}>
              <X className="size-3.5" /> Reject
            </Button>
            <Button size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ id: p.id, approve: true })}>
              <Check className="size-3.5" /> Approve
            </Button>
          </span>
        </div>
      )}
      {decide.error && <p className="text-xs text-destructive">{decide.error.message}</p>}
    </article>
  );
}
