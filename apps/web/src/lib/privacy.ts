/**
 * "Hide amounts": blurs every money value in the app, for screen sharing. Remembered per browser and
 * synced across tabs. The flag is a class on <html>, set when this module loads (before the first paint),
 * and index.css blurs anything marked `.private` under it.
 */
import { useSyncExternalStore } from "react";

const KEY = "orion.amounts.hidden";
const listeners = new Set<() => void>();

function stored(): boolean {
  try {
    return localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

let hidden = false;

function apply(next: boolean) {
  hidden = next;
  document.documentElement.classList.toggle("amounts-hidden", next);
  listeners.forEach((l) => l());
}

export function setAmountsHidden(next: boolean) {
  try {
    localStorage.setItem(KEY, next ? "1" : "0");
  } catch {
    /* private mode */
  }
  apply(next);
}

export const toggleAmountsHidden = () => setAmountsHidden(!hidden);

apply(stored());
window.addEventListener("storage", (e) => {
  if (e.key === KEY || e.key === null) apply(stored());
});

function subscribe(l: () => void) {
  listeners.add(l);
  return () => void listeners.delete(l);
}

/** Only needed where CSS cannot reach: canvas labels and native `title` tooltips. */
export const useAmountsHidden = () => useSyncExternalStore(subscribe, () => hidden);

/** Config and feature keys that hold money (capital_inr, llm_budget_usd…); usdt_inr is a public exchange rate. */
export const isMoneyKey = (key: string) =>
  !/(^|\.)usdt_inr$/.test(key) && /_(inr|usd|usdt)(_|$)|premium_per_lot/.test(key);

const NUM = String.raw`[+\-−]?\d[\d,]*(?:\.\d+)?(?:[-–]\d[\d,.]*\d|[-–]\d)?`;
const SCALE = String.raw`(?:\s?(?:k|L|lakhs?|Cr|crores?)\b)?`;
/** Money inside a sentence: marked with a currency, or following a word such as "P&L" or "lost". */
const MONEY = new RegExp(
  [
    String.raw`[+\-−]?(?:₹|\$|\bRs\.?|\bINR)\s?${NUM}${SCALE}`,
    String.raw`[+\-−]?\b\d[\d,]*(?:\.\d+)?\s?(?:USDT|INR|rupees|lakhs?|crores?)\b`,
    String.raw`(\b(?:P&L|PnL|profit|loss|lost|gained|made|charges|net|gross)(?: (?:of|was|is|at))?:? \(?)(${NUM})(?![\d,.]*\d|\s?(?:%|×|(?:R|x|trades?|times|points?|pts|lots?|days?)\b))`,
  ].join("|"),
  "gi",
);

export type Segment = { text: string; money: boolean };

/** Splits a sentence into plain and money parts; joined back together they are the original text. */
export function splitMoney(text: string): Segment[] {
  const out: Segment[] = [];
  let at = 0;
  const push = (end: number, money: boolean) => {
    if (end > at) out.push({ text: text.slice(at, end), money });
    at = end;
  };
  for (const m of text.matchAll(MONEY)) {
    push(m.index + (m[1]?.length ?? 0), false);
    push(m.index + m[0].length, true);
  }
  push(text.length, false);
  return out;
}
