/** Wording for the morning and closing briefs. All days and times are IST. */
import type { MarketPrice } from "@/api/client";

import { istDay } from "./day";

const dayMs = 86_400_000;
const at = (day: string) => new Date(`${day}T00:00:00Z`).getTime();

/** "today", "yesterday", "on Wed 6 Jan". */
export function dayName(day: string, now: number): string {
  const ahead = Math.round((at(day) - at(istDay(now))) / dayMs);
  if (ahead === 0) return "today";
  if (ahead === -1) return "yesterday";
  const d = new Date(at(day));
  const part = (o: Intl.DateTimeFormatOptions) => d.toLocaleDateString("en-GB", { ...o, timeZone: "UTC" });
  return `on ${part({ weekday: "short" })} ${part({ day: "numeric" })} ${part({ month: "short" })}`;
}

export const signedPct = (n: number) => `${n > 0 ? "+" : n < 0 ? "−" : ""}${Math.abs(n).toFixed(2)}%`;

export const price = (p: Pick<MarketPrice, "price">) =>
  p.price.toLocaleString("en-IN", p.price >= 1000 ? { maximumFractionDigits: 0 } : { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** "bought ₹1,493 cr" / "sold ₹812 cr". */
export const flow = (crore: number) =>
  `${crore < 0 ? "sold" : "bought"} ₹${Math.abs(crore).toLocaleString("en-IN", { maximumFractionDigits: 0 })} cr`;

/** "Nifty rose 0.92% and closed near the day's high, in a range of 25,045 to 25,310." */
export function closeLine(p: MarketPrice): string | null {
  if (p.high == null || p.low == null || p.change_pct == null || p.high <= p.low) return null;
  const at = (p.price - p.low) / (p.high - p.low);
  const where = at >= 0.8 ? "near the day's high" : at <= 0.2 ? "near the day's low" : "mid-range";
  const move = p.change_pct === 0 ? "ended flat" : `${p.change_pct > 0 ? "rose" : "fell"} ${Math.abs(p.change_pct).toFixed(2)}%`;
  return `${p.label} ${move} and closed ${where}, in a range of ${price({ price: p.low })} to ${price({ price: p.high })}.`;
}

/** The two strongest and two weakest sectors. */
export function sectorLine(sectors: { label: string; change_pct: number }[]): string | null {
  if (sectors.length < 4) return null;
  const list = (xs: typeof sectors) => xs.map((s) => `${s.label} ${signedPct(s.change_pct)}`).join(", ");
  return `Strongest: ${list(sectors.slice(0, 2))}. Weakest: ${list(sectors.slice(-2).reverse())}.`;
}
