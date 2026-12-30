/** The app's six menus. Every page belongs to exactly one; its pages show as tabs under it. */
import { CalendarClock, ChartCandlestick, Layers, ListChecks, Settings2, Users } from "lucide-react";
import type { ComponentType } from "react";

export type NavTab = { to: string; label: string; end?: boolean };
export type NavGroup = {
  to: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  tabs: NavTab[];
  /** Path prefixes of pages that are reached from these tabs rather than listed as one. */
  also?: string[];
};

export const NAV: NavGroup[] = [
  {
    to: "/", label: "Overview", icon: CalendarClock, also: ["/dashboard"],
    tabs: [
      { to: "/", label: "Day", end: true },
      { to: "/live", label: "Live" },
      { to: "/floor", label: "Floor" },
      { to: "/inbox", label: "Inbox" },
      { to: "/expiries", label: "Expiries" },
    ],
  },
  { to: "/charts", label: "Charts", icon: ChartCandlestick, tabs: [{ to: "/charts", label: "Charts" }] },
  {
    to: "/decisions", label: "Trades", icon: ListChecks, also: ["/scans"],
    tabs: [
      { to: "/decisions", label: "Decisions" },
      { to: "/positions", label: "Positions" },
      { to: "/results", label: "Results" },
      { to: "/journal", label: "Journal" },
    ],
  },
  {
    to: "/desks", label: "Desks", icon: Layers, also: ["/config/desk"],
    tabs: [
      { to: "/desks", label: "All desks" },
      { to: "/portfolio", label: "Portfolio" },
      { to: "/trend", label: "Index trend" },
      { to: "/swing", label: "Post-results" },
      { to: "/crypto", label: "Crypto" },
    ],
  },
  {
    to: "/agents", label: "Team", icon: Users, also: ["/config/agent"],
    tabs: [
      { to: "/agents", label: "Agents" },
      { to: "/org", label: "Org" },
      { to: "/research", label: "Research" },
      { to: "/costs", label: "Costs" },
    ],
  },
  {
    to: "/config", label: "Settings", icon: Settings2,
    tabs: [
      { to: "/config", label: "All settings", end: true },
      { to: "/config/risk", label: "Risk" },
      { to: "/strategies", label: "Strategies" },
      { to: "/routines", label: "Routines" },
      { to: "/alerts", label: "Alerts" },
      { to: "/widget", label: "Phone widget" },
      { to: "/activity", label: "Activity" },
      { to: "/settings", label: "System" },
    ],
  },
];

const under = (path: string, prefix: string) => path === prefix || (prefix !== "/" && path.startsWith(`${prefix}/`));

/** The menu a path belongs to: the longest matching tab or prefix wins. */
export function groupFor(path: string): NavGroup | undefined {
  let best: NavGroup | undefined;
  let len = 0;
  for (const g of NAV) {
    for (const p of [...g.tabs.map((t) => t.to), ...(g.also ?? [])]) {
      if (under(path, p) && p.length > len) {
        best = g;
        len = p.length;
      }
    }
  }
  return best;
}
