import {
  CalendarDays,
  BellRing,
  LogOut,
  Activity,
  BookOpen,
  Bot,
  Briefcase,
  CalendarClock,
  ChartCandlestick,
  ChartNoAxesCombined,
  CircleDollarSign,
  Gauge,
  RadioTower,
  Inbox,
  LayoutDashboard,
  Eye,
  EyeOff,
  Layers,
  Moon,
  ListChecks,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings2,
  Smartphone,
  ShieldAlert,
  SlidersHorizontal,
  Sun,
  Users,
  Wallet,
  Bitcoin,
  TrendingUp,
} from "lucide-react";
import { createContext, useContext, useEffect, useState, type ComponentType } from "react";
import { NavLink } from "react-router-dom";

import { useAccount, useAgentsStatus, useAuthAction, useAuthStatus, useConfig, useLtOrders, useSaveConfig } from "@/api/client";
import { OrionMark } from "@/components/brand/Logo";
import { AgentDot } from "@/components/trading/Presence";
import { toggleAmountsHidden, useAmountsHidden } from "@/lib/privacy";
import { cn, initials } from "@/lib/utils";

const STORAGE_KEY = "orion.sidebar.collapsed";

/** Desktop sidebar collapsed to an icon rail; remembered per browser, toggled with ⌘B / Ctrl+B. */
export function useSidebarCollapsed() {
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem(STORAGE_KEY) === "1";
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, collapsed ? "1" : "0");
    } catch {
      /* private mode */
    }
  }, [collapsed]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "b") {
        e.preventDefault();
        setCollapsed((c) => !c);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return [collapsed, () => setCollapsed((c) => !c)] as const;
}

const Collapsed = createContext(false);

/** One-click light/dark switch; saves Settings > Appearance so it sticks everywhere. */
function ThemeToggle({ className }: { className: string }) {
  const appearance = useConfig<{ theme: string }>("appearance");
  const save = useSaveConfig("appearance", "default");
  const doc = appearance.data;
  const theme = doc?.data.theme ?? "dark";
  const dark = theme === "dark" || (theme === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  const label = dark ? "Switch to light theme" : "Switch to dark theme";
  const flip = () => {
    if (!doc || save.isPending) return;
    const next = dark ? "light" : "dark";
    document.documentElement.classList.toggle("dark", next === "dark");
    save.mutate(
      { data: { ...doc.data, theme: next }, base_version: doc.version, note: `Theme → ${next} (sidebar)` },
      { onError: () => document.documentElement.classList.toggle("dark", dark) },
    );
  };
  return (
    <button type="button" onClick={flip} disabled={!doc} className={className} aria-label={label} title={label}>
      {dark ? <Sun className="size-4" /> : <Moon className="size-4" />}
    </button>
  );
}

/** Blurs every money value for screen sharing; also ⌥H / Alt+H (see Layout). */
export function AmountsToggle({ className, iconClass = "size-4" }: { className: string; iconClass?: string }) {
  const hidden = useAmountsHidden();
  const label = hidden ? "Show amounts (⌥H)" : "Hide amounts (⌥H)";
  return (
    <button type="button" onClick={toggleAmountsHidden} className={cn(className, hidden && "text-orion-accent")}
            aria-label={label} title={label}>
      {hidden ? <EyeOff className={iconClass} /> : <Eye className={iconClass} />}
    </button>
  );
}

type Item = { to: string; label: string; icon: ComponentType<{ className?: string }>; end?: boolean; badge?: number };

const TRADING: Item[] = [
  { to: "/live", label: "Live", icon: RadioTower },
  { to: "/charts", label: "Charts", icon: ChartNoAxesCombined },
  { to: "/floor", label: "Floor", icon: Gauge },
  { to: "/decisions", label: "Decisions", icon: ListChecks },
  { to: "/positions", label: "Positions", icon: ChartCandlestick },
  { to: "/portfolio", label: "Portfolio", icon: Wallet },
  { to: "/trend", label: "Index trend", icon: TrendingUp },
  { to: "/swing", label: "Post-results", icon: TrendingUp },
  { to: "/crypto", label: "Crypto", icon: Bitcoin },
  { to: "/expiries", label: "Expiries", icon: CalendarDays },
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

const navClass = ({ isActive }: { isActive: boolean }, collapsed = false) =>
  cn(
    collapsed && "justify-center",
    "mx-2 flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-(length:--text-compact) font-medium transition-colors",
    isActive
      ? "bg-sidebar-accent text-sidebar-accent-foreground"
      : "text-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
  );

function NavItem({ item }: { item: Item }) {
  const Icon = item.icon;
  const collapsed = useContext(Collapsed);
  return (
    <NavLink to={item.to} end={item.end} className={(a) => cn(navClass(a, collapsed), "relative")}
             title={collapsed ? item.label : undefined} aria-label={collapsed ? item.label : undefined}>
      <Icon className="size-4 shrink-0" />
      {!collapsed && <span className="min-w-0 flex-1 truncate">{item.label}</span>}
      {item.badge ? (
        collapsed ? (
          <span className="absolute top-0.5 right-1 size-2 rounded-full bg-foreground" aria-hidden />
        ) : (
          <span className="rounded-full bg-foreground px-1.5 font-mono text-[10px] text-background">{item.badge}</span>
        )
      ) : null}
    </NavLink>
  );
}

function SectionLabel({ children }: { children: string }) {
  if (useContext(Collapsed)) return <div className="mx-4 mt-4 mb-2 border-t border-sidebar-border" aria-hidden />;
  return (
    <div className="px-5 pt-5 pb-1.5 font-mono text-(length:--text-nano) font-medium tracking-widest text-muted-foreground uppercase">
      {children}
    </div>
  );
}

function AgentsSection() {
  const agents = useAgentsStatus();
  const collapsed = useContext(Collapsed);
  return (
    <>
      <SectionLabel>Agents</SectionLabel>
      <div className="flex flex-col gap-0.5">
        {agents.data?.map((a) => (
          <NavLink key={a.key} to={`/agents/${a.key}`} className={(s) => navClass(s, collapsed)}
                   title={collapsed ? `${a.name}: ${a.doing ? a.doing.doing : a.note}` : a.doing ? a.doing.doing : a.note}>
            {collapsed ? (
              <span className="relative grid size-5 place-items-center font-mono text-[10px] text-muted-foreground">
                {initials(a.name).slice(0, 2)}
                <AgentDot status={a.status} className="absolute -right-1 -bottom-0.5 ring-2 ring-sidebar" />
              </span>
            ) : (
              <>
                <AgentDot status={a.status} />
                <span className="min-w-0 flex-1 truncate">{a.name}</span>
                {a.status === "working" && <span className="text-[10px] text-[var(--status-agent-running)]">working</span>}
              </>
            )}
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

export function Sidebar({ onSearch, collapsed = false, onToggle }: {
  onSearch: () => void;
  collapsed?: boolean;
  onToggle?: () => void;
}) {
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

  const iconBtn = "rounded-md p-1 text-muted-foreground hover:bg-sidebar-accent hover:text-foreground";
  const toggle = onToggle && (
    <button type="button" onClick={onToggle} className={iconBtn}
            aria-label={collapsed ? "Expand sidebar (⌘B)" : "Collapse sidebar (⌘B)"}
            title={collapsed ? "Expand sidebar (⌘B)" : "Collapse sidebar (⌘B)"}>
      {collapsed ? <PanelLeftOpen className="size-4" /> : <PanelLeftClose className="size-4" />}
    </button>
  );

  return (
    <Collapsed.Provider value={collapsed}>
    <aside className={cn("flex h-full w-full shrink-0 flex-col border-r border-sidebar-border bg-sidebar transition-[width] duration-200",
      collapsed ? "md:w-14" : "md:w-60")}>
      {collapsed ? (
        <div className="flex flex-col items-center gap-2 py-4">
          <OrionMark className="size-7" title={name} />
          {toggle}
          <button type="button" onClick={onSearch} className={iconBtn} aria-label="Search (⌘K)" title="Search (⌘K)">
            <Search className="size-4" />
          </button>
          <AmountsToggle className={iconBtn} />
          <ThemeToggle className={iconBtn} />
        </div>
      ) : (
        <div className="flex items-center gap-1 px-4 py-4">
          <OrionMark className="mr-1 size-7" title={name} />
          <span className="min-w-0 flex-1 truncate text-sm font-semibold">{name}</span>
          <button type="button" onClick={onSearch} className={iconBtn} aria-label="Search (⌘K)">
            <Search className="size-4" />
          </button>
          <AmountsToggle className={iconBtn} />
          <ThemeToggle className={iconBtn} />
          {toggle}
        </div>
      )}

      <nav className="flex min-h-0 flex-1 flex-col overflow-y-auto pb-4 scrollbar-auto-hide">
        <div className="flex flex-col gap-0.5">
          <NavItem item={{ to: "/", label: "Dashboard", icon: LayoutDashboard, end: true }} />
          <NavItem item={{ to: "/inbox", label: "Inbox", icon: Inbox, badge: inboxCount || undefined }} />
        </div>
        {order.filter((s) => SECTIONS[s]).map((s) => (
          <div key={s}>{SECTIONS[s]!()}</div>
        ))}
      </nav>

      <div className={cn("flex items-center gap-2 border-t border-sidebar-border py-3", collapsed ? "flex-col px-2" : "px-4")}>
        <span title={collapsed ? user?.username ?? "Board" : undefined} className="grid size-7 place-items-center rounded-full bg-muted font-mono text-[11px] uppercase">
          {initials(user?.username ?? "Board").slice(0, 2) || "BO"}
        </span>
        <span className={cn("min-w-0 flex-1", collapsed && "hidden")}>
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
    </Collapsed.Provider>
  );
}
