import { describe, expect, it } from "vitest";

import { closeLine, dayName, flow, price, sectorLine, signedPct } from "@/lib/market";

const now = new Date("2027-01-06T21:10:00+05:30").getTime();

describe("morning brief wording", () => {
  it("names days from the reader's side", () => {
    expect(["2027-01-06", "2027-01-05", "2027-01-01"].map((d) => dayName(d, now))).toEqual(["today", "yesterday", "on Fri 1 Jan"]);
  });

  it("sums up the close", () => {
    const p = { key: "nifty", label: "Nifty", price: 25309.9, change_pct: 0.92, trading: false, high: 25309.9, low: 25045.1 };
    expect(closeLine(p)).toBe("Nifty rose 0.92% and closed near the day's high, in a range of 25,045 to 25,310.");
    expect(closeLine({ ...p, price: 25060, change_pct: -1 })).toContain("fell 1.00% and closed near the day's low");
    expect(closeLine({ ...p, high: undefined })).toBeNull();
    const s = (label: string, change_pct: number) => ({ label, change_pct });
    expect(sectorLine([s("Metal", 2), s("Realty", 1), s("IT", 0), s("Auto", -1), s("Pharma", -2)]))
      .toBe("Strongest: Metal +2.00%, Realty +1.00%. Weakest: Pharma −2.00%, Auto −1.00%.");
    expect(sectorLine([])).toBeNull();
  });

  it("formats numbers", () => {
    expect([signedPct(0.923), signedPct(-2.1), signedPct(0)]).toEqual(["+0.92%", "−2.10%", "0.00%"]);
    expect([price({ price: 124440 }), price({ price: 13.4 })]).toEqual(["1,24,440", "13.40"]);
    expect([flow(1492.6), flow(-812)]).toEqual(["bought ₹1,493 cr", "sold ₹812 cr"]);
  });
});
