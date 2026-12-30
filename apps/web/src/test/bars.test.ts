import { describe, expect, it } from "vitest";

import { barClose, barCountdown, sessionOpen } from "@/lib/bars";

const ist = (s: string) => Date.parse(`${s}+05:30`);
const close = (ex: string, iv: string, at: string) => {
  const t = barClose(ex, iv, ist(at));
  return t === null ? null : new Date(t + 330 * 60_000).toISOString().slice(0, 16);
};

describe("barClose", () => {
  it("anchors NSE bars at 09:15 and ends the last one with the session", () => {
    expect(close("NSE", "5m", "2026-12-30T10:02:10")).toBe("2026-12-30T10:05");
    expect(close("NSE", "5m", "2026-12-30T10:05:00")).toBe("2026-12-30T10:10");
    expect(close("NSE", "30m", "2026-12-30T10:02:10")).toBe("2026-12-30T10:15");
    expect(close("NSE_INDEX", "1h", "2026-12-30T10:02:10")).toBe("2026-12-30T10:15");
    expect(close("NSE", "4h", "2026-12-30T12:00:00")).toBe("2026-12-30T13:15");
    expect(close("NSE", "4h", "2026-12-30T14:00:00")).toBe("2026-12-30T15:30");
    expect(close("NSE", "D", "2026-12-30T10:00:00")).toBe("2026-12-30T15:30");
  });
  it("anchors MCX bars at 09:00 and follows US daylight time for the close", () => {
    expect(close("MCX", "4h", "2026-12-30T18:40:00")).toBe("2026-12-30T21:00");
    expect(close("MCX", "D", "2026-12-30T18:40:00")).toBe("2026-12-30T23:55");
    expect(close("MCX", "D", "2026-07-15T18:40:00")).toBe("2026-07-15T23:30");
    expect(sessionOpen("MCX", ist("2026-12-30T23:40:00"))).toBe(true);
    expect(sessionOpen("MCX", ist("2026-07-15T23:40:00"))).toBe(false);
  });
  it("follows UTC for crypto, at any hour", () => {
    expect(close("CRYPTO", "4h", "2026-12-27T03:00:00")).toBe("2026-12-27T05:30");
    expect(close("CRYPTO", "D", "2026-12-27T03:00:00")).toBe("2026-12-27T05:30");
    expect(close("CRYPTO", "D", "2026-12-27T06:00:00")).toBe("2026-12-28T05:30");
    expect(close("CRYPTO", "W", "2026-12-27T06:00:00")).toBe("2026-12-28T05:30"); // Sunday, UTC week ends
    expect(close("CRYPTO", "M", "2026-12-30T06:00:00")).toBe("2027-01-01T05:30");
  });
  it("ends weeks and months with their last weekday session", () => {
    expect(close("NSE", "W", "2026-12-30T10:00:00")).toBe("2027-01-01T15:30"); // Wednesday -> Friday
    expect(close("NSE", "M", "2026-12-30T10:00:00")).toBe("2026-12-31T15:30");
    expect(close("NSE", "M", "2026-10-05T10:00:00")).toBe("2026-10-30T15:30"); // the 31st is a Saturday
  });
  it("is null while the market is closed", () => {
    expect(close("NSE", "5m", "2026-12-30T15:30:00")).toBeNull();
    expect(close("NSE", "5m", "2026-12-30T09:14:59")).toBeNull();
    expect(close("MCX", "5m", "2026-12-27T12:00:00")).toBeNull();
  });
});

it("formats the time left", () => {
  expect(barCountdown(272_000)).toBe("04:32");
  expect(barCountdown(200)).toBe("00:01");
  expect(barCountdown(3_872_000)).toBe("1:04:32");
  expect(barCountdown(2 * 86_400_000 + 4 * 3_600_000)).toBe("2d 04h");
});
