import { describe, expect, it } from "vitest";
import { featureRows } from "../pages/Trading";

describe("featureRows", () => {
  it("flattens nested features and skips the regime", () => {
    const rows = featureRows({ delta: 0.52, chain: { moneyness: "ATM", mini: true }, regime: { adx: 21 }, tags: ["a", "b"] });
    expect(rows).toEqual([["delta", "0.52"], ["chain.moneyness", "ATM"], ["chain.mini", "true"], ["tags", "a, b"]]);
  });
});
