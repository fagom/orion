import { describe, expect, it } from "vitest";

import type { DecisionRow, DeskStatus } from "@/api/client";
import { headline, quietDesks, quietEvent } from "@/lib/quiet";

const NOW = new Date("2026-12-31T17:00:00+05:30").getTime();
const calm = { loaded: true, failed: false, halted: false, running: true, waiting: 0, open: 0 };
const desk = (over: Partial<DeskStatus>) =>
  ({ desk_key: "mcx-options", name: "MCX Options", enabled: true, in_session: true, session_open: "09:00",
     next_scan_at: "2026-12-31T17:15:05+05:30", ...over }) as DeskStatus;

describe("headline", () => {
  it("says the most urgent thing", () => {
    expect(headline(calm)).toBe("All quiet.");
    expect(headline({ ...calm, open: 2 })).toBe("2 items open.");
    expect(headline({ ...calm, open: 2, waiting: 1 })).toBe("One item waiting for you.");
    expect(headline({ ...calm, waiting: 1, running: false })).toBe("Not running.");
    expect(headline({ ...calm, halted: true, running: false })).toBe("Stopped for today.");
  });
  it("never says all quiet when it cannot know", () => {
    expect(headline({ ...calm, loaded: false })).toBe("Loading…");
    expect(headline({ ...calm, failed: true })).toBe("Can't load everything.");
  });
});

describe("quietDesks", () => {
  const text = (d: Partial<DeskStatus>, open = {}, dec: unknown[] = []) =>
    quietDesks([desk(d)], open, dec as DecisionRow[], NOW).map((x) => `${x.name}: ${x.text}`)[0];
  it("describes each state", () => {
    expect(text({})).toBe("Commodities: Next 17:15");
    expect(text({}, { "mcx-options": 1 })).toBe("Commodities: One item open");
    expect(text({ in_session: false, next_scan_at: "2027-01-01T09:15:05+05:30" })).toBe("Commodities: Closed until Fri 09:00");
    expect(text({ enabled: false })).toBeUndefined();
  });
  it("shows a held item for an hour", () => {
    const held = (at: string) => [{ desk_key: "mcx-options", status: "blocked", created_at: at }];
    expect(text({}, {}, held("2026-12-31T16:30:00+05:30"))).toBe("Commodities: One item held");
    expect(text({}, {}, held("2026-12-31T15:30:00+05:30"))).toBe("Commodities: Next 17:15");
  });
});

it("describes events without a symbol or a result", () => {
  expect(quietEvent({ kind: "gate", outcome: "block" })).toBe("the risk check held one item");
  expect(quietEvent({ kind: "exit", outcome: "loss" })).toBe(quietEvent({ kind: "exit", outcome: "win" }));
});
