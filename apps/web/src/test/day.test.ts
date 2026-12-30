import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import type { DecisionRow, DeskStatus, Position } from "../api/client";
import { groupFor, NAV } from "../components/layout/nav";
import { comingUp, countdown, dayRange, ideasOn, istDay, istMinute, lanesFor, nextScan, tradesOn, whenIst } from "../lib/day";

const DAY = "2026-12-30";
const at = (t: string, day = DAY) => `${day}T${t}:00+05:30`;
const pos = (id: string, opened: string, closed: string | null, net = 0, extra: Partial<Position> = {}) =>
  ({ id, desk_key: "idx", symbol: "NIFTY05JAN26000CE", underlying: "NIFTY", instrument: "options", opened_at: opened,
     closed_at: closed, net_pnl: closed ? net : null, ...extra }) as Position;
const desk = (key: string, extra: Partial<DeskStatus> = {}) =>
  ({ desk_key: key, name: key, enabled: true, trading_day: true, in_session: true, session_open: "09:15", session_close: "15:30",
     square_off: "15:15", next_scan_at: null, ...extra }) as DeskStatus;

describe("IST clock", () => {
  it("uses IST whatever zone the timestamp is in", () => {
    expect(istMinute("2026-12-30T03:45:00Z")).toBe(9 * 60 + 15);
    expect(istDay("2026-12-29T19:00:00Z")).toBe(DAY);
  });
});

describe("tradesOn", () => {
  const now = 12 * 60;
  it("colours by result and stretches open trades to now", () => {
    const t = tradesOn(DAY, now, [pos("a", at("09:45"), at("11:18"), 50), pos("b", at("10:00"), at("10:30"), -5), pos("c", at("11:00"), null)]);
    expect(t.map((x) => [x.id, x.kind, x.start, x.end])).toEqual([["a", "win", 585, 678], ["b", "loss", 600, 630], ["c", "open", 660, 720]]);
  });
  it("keeps trades carried in from earlier days, drops ones already finished, and ignores duplicates", () => {
    const carried = pos("a", at("22:00", "2026-12-28"), null);
    const t = tradesOn(DAY, now, [carried, carried, pos("b", at("10:00", "2026-12-28"), at("11:00", "2026-12-29"))]);
    expect(t).toHaveLength(1);
    expect(t[0]).toMatchObject({ start: 0, end: now, carried: true });
  });
  it("names options by direction and other trades by symbol", () => {
    const t = tradesOn(DAY, now, [pos("a", at("10:00"), null, 0, { symbol: "NIFTY05JAN26000PE" }),
      pos("b", at("10:01"), null, 0, { symbol: "ETHUSDT", underlying: null, instrument: "futures" })]);
    expect(t.map((x) => x.label)).toEqual(["NIFTY put", "ETHUSDT"]);
  });
});

describe("lanes and range", () => {
  it("puts overlapping trades on separate rows and shows desks that traded even if now disabled", () => {
    const trades = tradesOn(DAY, 720, [pos("a", at("09:45"), at("11:00")), pos("b", at("10:00"), at("10:30")), pos("c", at("11:05"), null),
      pos("d", at("10:00"), null, 0, { desk_key: "old" })]);
    const lanes = lanesFor([desk("idx"), desk("old", { enabled: false })], trades, []);
    expect(lanes.map((l) => l.key)).toEqual(["idx", "old"]);
    expect(lanes[0]!.rows.map((r) => r.map((t) => t.id))).toEqual([["a", "c"], ["b"]]);
  });
  it("covers market hours and now, and a 24-hour desk does not stretch it", () => {
    const lanes = lanesFor([desk("idx"), desk("crypto", { session_open: "00:00", session_close: "24:00" })], [], []);
    expect(dayRange(lanes, 17 * 60 + 5)).toEqual([540, 1080]);
  });
  it("still has a usable width with no desks", () => {
    const [a, b] = dayRange([], 5);
    expect(b - a).toBeGreaterThanOrEqual(120);
    expect(a).toBeGreaterThanOrEqual(0);
  });
});

describe("ideas, coming up and next scan", () => {
  const now = new Date(at("12:00")).getTime();
  it("lists only today's ideas that did not fill", () => {
    const d = (id: string, status: string, created: string) => ({ id, status, created_at: created, symbol: "ETH", side: "SELL", desk_key: "crypto" }) as DecisionRow;
    expect(ideasOn(DAY, [d("1", "filled", at("10:00")), d("2", "blocked", at("11:00")), d("3", "vetoed", at("11:00", "2026-12-29"))]).map((i) => i.id)).toEqual(["2"]);
  });
  it("sorts next scans and square-offs, skipping past ones", () => {
    const up = comingUp([desk("idx", { next_scan_at: at("12:15") }), desk("mcx", { next_scan_at: at("09:00", "2026-12-31"), in_session: false }),
      desk("late", { square_off: "11:00" }), desk("crypto", { square_off: "—" })], now);
    expect(up.map((u) => u.key)).toEqual(["idx-scan", "idx-off", "mcx-scan"]);
    expect(whenIst(up[2]!.at, now)).toBe("Thu 09:00");
  });
});

describe("nextScan", () => {
  const now = new Date(at("12:00")).getTime();
  it("groups desks due together and paces the bar by the shortest timeframe", () => {
    const n = nextScan([desk("mcx", { timeframe: "15m", next_scan_at: at("12:05") }), desk("idx", { timeframe: "5m", next_scan_at: at("12:05") }),
      desk("crypto", { timeframe: "4h", next_scan_at: at("13:30") }), desk("off", { enabled: false, next_scan_at: at("12:01") })], now)!;
    expect(n.desks).toEqual(["mcx", "idx"]);
    expect(n.progress).toBeCloseTo(0, 1);
  });
  it("measures how much of the wait has passed", () => {
    expect(nextScan([desk("mcx", { timeframe: "15m", next_scan_at: at("12:05") })], now)?.progress).toBeCloseTo(66.67, 1);
  });
  it("shows no bar when the next scan is further away than one step, and nothing without a scan", () => {
    expect(nextScan([desk("idx", { timeframe: "5m", next_scan_at: at("09:20", "2026-12-31") })], now)?.progress).toBeNull();
    expect(nextScan([desk("idx")], now)).toBeNull();
  });
  it("counts down in minutes and seconds, then hours", () => {
    expect([countdown(245_000), countdown(7_800_000), countdown(-5)]).toEqual(["4m 05s", "2h 10m", "0m 00s"]);
  });
});

describe("menus", () => {
  it("gives every route a menu, so no page is orphaned", () => {
    const routes = [...readFileSync("src/main.tsx", "utf8").matchAll(/path: "([^"]+)"/g)].map((m) => m[1]!.replace(/:\w+/g, "x"));
    expect(routes.length).toBeGreaterThan(28);
    expect(routes.filter((r) => !groupFor(r))).toEqual([]);
  });
  it("points every tab at a real route", () => {
    const src = readFileSync("src/main.tsx", "utf8");
    const missing = NAV.flatMap((g) => g.tabs).filter((t) => !src.includes(`path: "${t.to}"`) && t.to !== "/config/risk");
    expect(missing).toEqual([]);
  });
  it.each([["/", "Overview"], ["/decisions/abc", "Trades"], ["/config/risk", "Settings"], ["/config/desk/x", "Desks"], ["/agents/cio", "Team"]])(
    "%s is under %s", (p, g) => expect(groupFor(p)?.label).toBe(g));
});
