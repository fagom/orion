/** The words on the quiet Overview. They say what is going on without naming a market, a trade or an amount. */
import type { DecisionRow, DeskStatus, LiveEvent } from "@/api/client";

import { istDay, whenIst } from "./day";

const items = (n: number) => (n === 1 ? "One item" : `${n} items`);

export type QuietState = {
  loaded: boolean;
  failed: boolean;
  halted: boolean;
  /** null: not known (the runner is a separate process). */
  running: boolean | null;
  waiting: number;
  open: number;
};

/** One sentence for the whole firm; the most urgent thing wins. */
export function headline(s: QuietState): string {
  if (s.failed) return "Can't load everything.";
  if (!s.loaded) return "Loading…";
  if (s.halted) return "Stopped for today.";
  if (s.running === false) return "Not running.";
  if (s.waiting) return `${items(s.waiting)} waiting for you.`;
  if (s.open) return `${items(s.open)} open.`;
  return "All quiet.";
}

const SHORT: Record<string, string> = {
  "index-options": "Index", "stock-options": "Stocks", "mcx-options": "Commodities", crypto: "Crypto",
};

export type QuietDesk = { key: string; name: string; text: string; tone: "closed" | "live" | "held" };

const HELD_FOR = 60 * 60_000;

/** Each enabled desk in a few words. A held idea shows for an hour. */
export function quietDesks(desks: DeskStatus[], openByDesk: Record<string, number>, decisions: DecisionRow[], now: number): QuietDesk[] {
  return desks.filter((d) => d.enabled).map((d) => {
    const held = decisions.filter((x) => x.desk_key === d.desk_key && x.status === "blocked"
      && now - new Date(x.created_at).getTime() < HELD_FOR).length;
    const open = openByDesk[d.desk_key] ?? 0;
    const next = d.next_scan_at ? whenIst(d.next_scan_at, now) : null;
    const base = { key: d.desk_key, name: SHORT[d.desk_key] ?? d.name };
    if (open) return { ...base, tone: "live", text: `${items(open)} open` };
    if (held) return { ...base, tone: "held", text: `${items(held)} held` };
    if (d.in_session) return { ...base, tone: "live", text: next ? `Next ${next}` : "Done for today" };
    if (!d.next_scan_at) return { ...base, tone: "closed", text: "Closed" };
    const day = istDay(d.next_scan_at) === istDay(now) ? "" : `${next!.split(" ")[0]} `;
    return { ...base, tone: "closed", text: `Closed until ${day}${d.session_open}` };
  });
}

/** An event in neutral words. */
export function quietEvent(e: Pick<LiveEvent, "kind" | "outcome">): string {
  if (e.outcome === "error") return "a step failed";
  switch (e.kind) {
    case "scan": return "a check found something";
    case "proposal": return "a new item came up";
    case "gate": return e.outcome === "block" ? "the risk check held one item" : "the risk check passed one item";
    case "agent": return "a review finished";
    case "fill": return "an item opened";
    case "exit": return "an item closed";
    default: return "an update came in";
  }
}
