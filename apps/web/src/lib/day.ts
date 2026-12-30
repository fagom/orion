/** Pure helpers for the day timeline. Everything is in IST minutes since midnight, whatever the browser's zone. */
import type { DecisionRow, DeskStatus, Position } from "@/api/client";

const IST_OFFSET_MIN = 330;
export const DAY_MIN = 1440;

const istMs = (at: string | number | Date) => new Date(at).getTime() + IST_OFFSET_MIN * 60_000;

/** The IST calendar day (YYYY-MM-DD) of an instant. */
export const istDay = (at: string | number | Date) => new Date(istMs(at)).toISOString().slice(0, 10);

/** Minutes since midnight IST. */
export const istMinute = (at: string | number | Date) => {
  const d = new Date(istMs(at));
  return d.getUTCHours() * 60 + d.getUTCMinutes();
};

export const hhmm = (min: number) =>
  `${String(Math.floor(min / 60)).padStart(2, "0")}:${String(Math.floor(min % 60)).padStart(2, "0")}`;

export const parseHhmm = (s: string): number | null => {
  const m = /^(\d{1,2}):(\d{2})/.exec(s);
  return m ? Number(m[1]) * 60 + Number(m[2]) : null;
};

export type DayTrade = {
  id: string;
  kind: "win" | "loss" | "open";
  label: string;
  desk: string;
  /** Clamped to today: 0 when it was opened on an earlier day, `now` while it is open. */
  start: number;
  end: number;
  carried: boolean;
  position: Position;
};

export type DayIdea = { id: string; label: string; desk: string; at: number; status: DecisionRow["status"]; row: DecisionRow };

export const tradeLabel = (p: Pick<Position, "symbol" | "underlying" | "instrument">) => {
  const name = p.underlying ?? p.symbol;
  if (p.instrument !== "options") return name;
  return `${name} ${/PE$/.test(p.symbol) ? "put" : "call"}`;
};

/** Paper trades that were open at any time today, oldest first. */
export function tradesOn(day: string, nowMin: number, positions: Position[]): DayTrade[] {
  const out: DayTrade[] = [];
  const seen = new Set<string>();
  for (const p of positions) {
    if (seen.has(p.id)) continue;
    seen.add(p.id);
    const opened = istDay(p.opened_at);
    const closed = p.closed_at ? istDay(p.closed_at) : null;
    if (opened > day || (closed && closed < day)) continue;
    const start = opened < day ? 0 : istMinute(p.opened_at);
    const end = p.closed_at && closed === day ? istMinute(p.closed_at) : nowMin;
    out.push({
      id: p.id,
      kind: p.closed_at ? ((p.net_pnl ?? 0) >= 0 ? "win" : "loss") : "open",
      label: tradeLabel(p),
      desk: p.desk_key,
      start,
      end: Math.max(end, start),
      carried: opened < day,
      position: p,
    });
  }
  return out.sort((a, b) => a.start - b.start);
}

/** Decisions from today that did not become a trade. */
export function ideasOn(day: string, decisions: DecisionRow[]): DayIdea[] {
  return decisions
    .filter((d) => d.status !== "filled" && istDay(d.created_at) === day)
    .map((d) => ({
      id: d.id, label: `${d.symbol} ${d.side.toLowerCase()}`, desk: d.desk_key, at: istMinute(d.created_at), status: d.status, row: d,
    }))
    .sort((a, b) => a.at - b.at);
}

export type Lane = { key: string; name: string; open: number | null; close: number | null; rows: DayTrade[][]; ideas: DayIdea[] };

/** One lane per enabled desk, plus any desk that traded today; overlapping trades go on separate rows. */
export function lanesFor(desks: DeskStatus[], trades: DayTrade[], ideas: DayIdea[], minGap = 0): Lane[] {
  const lanes = new Map<string, Lane>();
  for (const d of desks) {
    if (!d.enabled) continue;
    lanes.set(d.desk_key, {
      key: d.desk_key, name: d.name, rows: [], ideas: [],
      open: d.trading_day ? parseHhmm(d.session_open) : null,
      close: d.trading_day ? parseHhmm(d.session_close) : null,
    });
  }
  const lane = (key: string) => {
    let l = lanes.get(key);
    if (!l) {
      l = { key, name: desks.find((d) => d.desk_key === key)?.name ?? key, open: null, close: null, rows: [], ideas: [] };
      lanes.set(key, l);
    }
    return l;
  };
  for (const t of trades) {
    const l = lane(t.desk);
    const row = l.rows.find((r) => Math.max(r[r.length - 1]!.end, r[r.length - 1]!.start + minGap) <= t.start);
    if (row) row.push(t);
    else l.rows.push([t]);
  }
  for (const i of ideas) lane(i.desk).ideas.push(i);
  return [...lanes.values()];
}

/** The hours to draw: market hours of the desks that keep them, widened to whatever happened and to now. */
export function dayRange(lanes: Lane[], nowMin: number): [number, number] {
  let from = Infinity;
  let to = -Infinity;
  const add = (a: number, b = a) => {
    from = Math.min(from, a);
    to = Math.max(to, b);
  };
  for (const l of lanes) {
    if (l.open != null && l.close != null && l.close - l.open < DAY_MIN) add(l.open, l.close);
    for (const t of l.rows.flat()) add(t.carried ? t.end : t.start, t.end);
    for (const i of l.ideas) add(i.at);
  }
  add(nowMin);
  if (to - from < 240) add(Math.max(0, from - 120), Math.min(DAY_MIN, to + 120));
  return [Math.floor(from / 60) * 60, Math.min(DAY_MIN, Math.ceil(to / 60) * 60)];
}

export type Upcoming = { key: string; at: string; name: string; text: string };

/** What the desks do next: their next scan (any day) and today's square-offs, soonest first. */
export function comingUp(desks: DeskStatus[], now: number): Upcoming[] {
  const day = istDay(now);
  const out: Upcoming[] = [];
  for (const d of desks) {
    if (!d.enabled) continue;
    if (d.next_scan_at && new Date(d.next_scan_at).getTime() > now) {
      out.push({ key: `${d.desk_key}-scan`, at: d.next_scan_at, name: d.name, text: "scans" });
    }
    const off = parseHhmm(d.square_off);
    if (d.in_session && off != null && off > istMinute(now)) {
      out.push({ key: `${d.desk_key}-off`, at: `${day}T${hhmm(off)}:00+05:30`, name: d.name, text: "closes its trades for the day" });
    }
  }
  return out.sort((a, b) => new Date(a.at).getTime() - new Date(b.at).getTime());
}

/** "17:15" today, "Thu 09:20" on another day. */
export function whenIst(at: string, now: number): string {
  const t = hhmm(istMinute(at));
  if (istDay(at) === istDay(now)) return t;
  return `${new Date(istMs(at)).toLocaleDateString("en-IN", { weekday: "short", timeZone: "UTC" })} ${t}`;
}

const stepMs = (timeframe: string) => {
  const m = /^(\d+)\s*(m|h|d)/i.exec(timeframe);
  return m ? Number(m[1]) * { m: 60_000, h: 3_600_000, d: 86_400_000 }[m[2]!.toLowerCase() as "m" | "h" | "d"] : null;
};

export type NextScan = {
  at: string;
  desks: string[];
  /** 0-100: how much of the wait since the previous scan has passed; null when the next one is not within one step. */
  progress: number | null;
};

/** The soonest scan, and every desk that scans at that same minute. */
export function nextScan(desks: DeskStatus[], now: number): NextScan | null {
  const due = desks
    .filter((d) => d.enabled && d.next_scan_at && new Date(d.next_scan_at).getTime() > now)
    .map((d) => ({ d, t: new Date(d.next_scan_at!).getTime() }))
    .sort((a, b) => a.t - b.t);
  const first = due[0];
  if (!first) return null;
  const together = due.filter((x) => x.t - first.t < 60_000);
  // Desks on different timeframes can land on the same minute: the shortest one sets the pace of the bar.
  const steps = together.map((x) => stepMs(x.d.timeframe)).filter((n) => n != null);
  const step = steps.length ? Math.min(...steps) : null;
  const left = first.t - now;
  return {
    at: first.d.next_scan_at!,
    desks: together.map((x) => x.d.name),
    progress: step && left <= step ? (1 - left / step) * 100 : null,
  };
}

/** "4m 05s", or "2h 10m" when it is over an hour. */
export function countdown(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m ${String(s % 60).padStart(2, "0")}s`;
}
