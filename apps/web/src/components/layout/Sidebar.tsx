import {
  BellRing,
  LogOut,
  Activity,
  BookOpen,
  Bot,
  Briefcase,
  CalendarClock,
  ChartCandlestick,
  CircleDollarSign,
  Gauge,
  RadioTower,
  Inbox,
  LayoutDashboard,
  Layers,
  ListChecks,
  Network,
  Search,
  Settings2,
  Smartphone,
  ShieldAlert,
  SlidersHorizontal,
  Users,
  Wallet,
} from "lucide-react";
import type { ComponentType } from "react";
import { NavLink } from "react-router-dom";

import { useAccount, useAgentsStatus, useAuthAction, useAuthStatus, useConfig, useLtOrders } from "@/api/client";
import { OrionMark } from "@/components/brand/Logo";
import { AgentDot } from "@/components/trading/Presence";
import { cn, initials } from "@/lib/utils";

type Item = { to: string; label: string; icon: ComponentType<{ className?: string }>; end?: boolean; badge?: number };

const TRADING: Item[] = [
  { to: "/live", label: "Live", icon: RadioTower },
  { to: "/floor", label: "Floor", icon: Gauge },
  { to: "/decisions", label: "Decisions", icon: ListChecks },
  { to: "/positions", label: "Positions", icon: ChartCandlestick },
  { to: "/portfolio", label: "Portfolio", icon: Wallet },
  { to: "/journal", label: "Journal", icon: BookOpen },
  { to: "/routines", label: "Routines", icon: CalendarClock },
];

const FIRM: Item[] = [
  { to: "/org", label: "Org", icon: Network },
  { to: "/desks", label: "Desks", icon: Briefcase },
  { to: "/strategies", label: "Strategies", icon: Layers },
  { to: "/config/risk", label: "Risk", icon: ShieldAlert },
  { to: "/config", label: "Config", icon: SlidersHorizontal, end: true },
  { to: "/costs", label: "Costs", icon: CircleDollarSign },
  { to: "/alerts", label: "Alerts", icon: BellRing },
  { to: "/widget", label: "Phone widget", icon: Smartphone },
  { to: "/activity", label: "Activity", icon: Activity },
  { to: "/settings", label: "Settings", icon: Settings2 },
];

const navClass = ({ isActive }: { isActive: boolean }) =>
  cn(
    "mx-2 flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-(length:--text-compact) font-medium transition-colors",
    isActive
      ? "bg-sidebar-accent text-sidebar-accent-foreground"
      : "text-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
  );

function NavItem({ item }: { item: Item }) {
  const Icon = item.icon;
  return (
    <NavLink to={item.to} end={item.end} className={navClass}>
      <Icon className="size-4 shrink-0" />
      <span className="min-w-0 flex-1 truncate">{item.label}</span>
      {item.badge ? (
        <span className="rounded-full bg-foreground px-1.5 font-mono text-[10px] text-background">{item.badge}</span>
      ) : null}
    </NavLink>
  );
}

function SectionLabel({ children }: { children: string }) {
  return (
    <div className="px-5 pt-5 pb-1.5 font-mono text-(length:--text-nano) font-medium tracking-widest text-muted-foreground uppercase">
      {children}
    </div>
  );
}

function AgentsSection() {
  const agents = useAgentsStatus();
  return (
    <>
      <SectionLabel>Agents</SectionLabel>
      <div className="flex flex-col gap-0.5">
        {agents.data?.map((a) => (
          <NavLink key={a.key} to={`/agents/${a.key}`} className={navClass} title={a.doing ? a.doing.doing : a.note}>
            <AgentDot status={a.status} />
            <span className="min-w-0 flex-1 truncate">{a.name}</span>
            {a.status === "working" && <span className="text-[10px] text-[var(--status-agent-running)]">working</span>}
          </NavLink>
        ))}
        <NavItem item={{ to: "/agents", label: "See all agents", icon: Users, end: true }} />
      </div>
    </>
  );
}

const SECTIONS: Record<string, () => React.ReactNode> = {
  trading: () => (
    <>
      <SectionLabel>Trading</SectionLabel>
      <div className="flex flex-col gap-0.5">
        {TRADING.map((i) => (
          <NavItem key={i.to} item={i} />
        ))}
      </div>
    </>
  ),
  agents: () => <AgentsSection />,
  firm: () => (
    <>
      <SectionLabel>Firm</SectionLabel>
      <div className="flex flex-col gap-0.5">
        {FIRM.map((i) => (
          <NavItem key={i.to} item={i} />
        ))}
      </div>
    </>
  ),
};

export function Sidebar({ onSearch }: { onSearch: () => void }) {
  const firm = useConfig<{ name: string }>("firm");
  const appearance = useConfig<{ sidebar_sections: string[] }>("appearance");
  const order = appearance.data?.data.sidebar_sections ?? ["trading", "agents", "firm"];
  const name = firm.data?.data.name ?? "Orion";
  const auth = useAuthStatus();
  const user = auth.data?.user;
  const logout = useAuthAction<undefined>("/auth/logout");
  const pending = useLtOrders("pending_approval");
  const account = useAccount();
  const inboxCount = (pending.data?.length ?? 0) + (account.data?.halted ? 1 : 0);

  return (
    <aside className="flex h-full w-full shrink-0 flex-col md:w-60 border-r border-sidebar-border bg-sidebar">
      <div className="flex items-center gap-2 px-4 py-4">
        <OrionMark className="size-7" title={name} />
        <span className="min-w-0 flex-1 truncate text-sm font-semibold">{name}</span>
        <button
          type="button"
          onClick={onSearch}
          className="rounded-md p-1 text-muted-foreground hover:bg-sidebar-accent hover:text-foreground"
          aria-label="Search (⌘K)"
        >
          <Search className="size-4" />
        </button>
      </div>

      <nav className="flex min-h-0 flex-1 flex-col overflow-y-auto pb-4 scrollbar-auto-hide">
        <div className="flex flex-col gap-0.5">
          <NavItem item={{ to: "/", label: "Dashboard", icon: LayoutDashboard, end: true }} />
          <NavItem item={{ to: "/inbox", label: "Inbox", icon: Inbox, badge: inboxCount || undefined }} />
        </div>
        {order.filter((s) => SECTIONS[s]).map((s) => (
          <div key={s}>{SECTIONS[s]!()}</div>
        ))}
      </nav>

      <div className="flex items-center gap-2 border-t border-sidebar-border px-4 py-3">
        <span className="grid size-7 place-items-center rounded-full bg-muted font-mono text-[11px] uppercase">
          {initials(user?.username ?? "Board").slice(0, 2) || "BO"}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm">{user?.username ?? "Board"}</span>
          {user && <span className="block truncate text-[11px] text-muted-foreground">{user.email}</span>}
        </span>
        {auth.data?.enabled ? (
          <button
            type="button"
            onClick={() => logout.mutate(undefined)}
            className="rounded-md p-1 text-muted-foreground hover:bg-sidebar-accent hover:text-foreground"
            aria-label="Sign out"
            title="Sign out"
          >
            <LogOut className="size-4" />
          </button>
        ) : (
          <Bot className="size-4 text-muted-foreground" aria-hidden />
        )}
      </div>
    </aside>
  );
}
