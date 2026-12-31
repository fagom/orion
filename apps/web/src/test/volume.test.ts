import { afterEach, expect, it } from "vitest";

import { loadPrefs } from "@/pages/Charts";

const save = (v: object) => localStorage.setItem("orion.chart.prefs", JSON.stringify(v));
afterEach(() => localStorage.clear());

it("moves saved charts from the volume panel to the built-in bars once", () => {
  save({ indicators: ["EMA", "VOL", "RSI"] });
  expect(loadPrefs()).toMatchObject({ volume: true, indicators: ["EMA", "RSI"] });
  // Chosen again later: kept.
  save({ volume: false, indicators: ["VOL"] });
  expect(loadPrefs()).toMatchObject({ volume: false, indicators: ["VOL"] });
});
