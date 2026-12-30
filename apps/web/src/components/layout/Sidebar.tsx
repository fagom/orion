import { Bot, Eye, EyeOff, LogOut, Moon, PanelLeftClose, PanelLeftOpen, Search, Sun } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";

import { useAccount, useAuthAction, useAuthStatus, useConfig, useLtOrders, usePendingProposals, useSaveConfig } from "@/api/client";
import { OrionMark } from "@/components/brand/Logo";
import { toggleAmountsHidden, useAmountsHidden } from "@/lib/privacy";
import { cn, initials } from "@/lib/utils";

import { groupFor, NAV } from "./nav";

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

/** One-click light/dark switch; saves Settings > Appearance so it sticks everywhere. */
export function ThemeToggle({ className, iconClass = "size-4" }: { className: string; iconClass?: string }) {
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
      {dark ? <Sun className={iconClass} /> : <Moon className={iconClass} />}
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

/** What is waiting for the board: long-term orders and desk changes to approve, and a trading halt. */
export function useInboxCount() {
  const pending = useLtOrders("pending_approval");
  const account = useAccount();
  const proposals = usePendingProposals();
  return (pending.data?.length ?? 0) + (proposals.data?.length ?? 0) + (account.data?.halted ? 1 : 0);
}

/** The six menus. Their pages show as tabs at the top of the page (SectionTabs). */
function MenuLinks({ collapsed }: { collapsed: boolean }) {
  const current = groupFor(useLocation().pathname);
  const inbox = useInboxCount();
  return NAV.map((g) => {
    const Icon = g.icon;
    const active = current === g;
    const badge = g.to === "/" && inbox ? inbox : null;
    return (
      <Link key={g.to} to={g.to} aria-current={active ? "page" : undefined}
            title={collapsed ? g.label : undefined} aria-label={collapsed ? g.label : undefined}
            className={cn(
              "relative mx-2 flex min-h-10 items-center gap-3 rounded-lg px-3 text-sm transition-colors",
              collapsed && "justify-center px-2",
              active ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground"
                : "text-foreground/80 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
            )}>
        <Icon className="size-4.5 shrink-0" />
        {!collapsed && <span className="min-w-0 flex-1 truncate">{g.label}</span>}
        {badge && (collapsed
          ? <span className="absolute top-1 right-1 size-2 rounded-full bg-foreground" aria-hidden />
          : <span className="rounded-full bg-foreground px-1.5 font-mono text-[10px] text-background" aria-label={`${badge} waiting for you`}>{badge}</span>)}
      </Link>
    );
  });
}

/** Phones: the same six menus along the bottom of the screen. */
export function BottomNav() {
  const current = groupFor(useLocation().pathname);
  const inbox = useInboxCount();
  return (
    <nav aria-label="Main" className="grid shrink-0 grid-cols-6 border-t border-border bg-sidebar pb-[env(safe-area-inset-bottom)] md:hidden">
      {NAV.map((g) => {
        const Icon = g.icon;
        const active = current === g;
        return (
          <Link key={g.to} to={g.to} aria-current={active ? "page" : undefined}
                className={cn("relative flex h-14 min-w-0 flex-col items-center justify-center gap-1 text-[11px]",
                  active ? "font-medium text-foreground" : "text-muted-foreground")}>
            <Icon className={cn("size-5", active && "text-orion-accent")} />
            {g.label}
            {g.to === "/" && inbox > 0 && <span className="absolute top-2 left-1/2 ml-2 size-2 rounded-full bg-[var(--day-held)]" aria-label={`${inbox} waiting for you`} />}
          </Link>
        );
      })}
    </nav>
  );
}

/** The pages inside the current menu. Scrolls sideways on phones, keeping the current tab in view. */
export function SectionTabs() {
  const { pathname } = useLocation();
  const group = groupFor(pathname);
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    const nav = ref.current;
    const tab = nav?.querySelector<HTMLElement>("[aria-current=page]");
    if (nav && tab) nav.scrollLeft = tab.offsetLeft - (nav.clientWidth - tab.offsetWidth) / 2;
  }, [pathname]);
  if (!group || group.tabs.length < 2) return null;
  return (
    <nav ref={ref} aria-label={`${group.label} pages`}
         className="relative flex gap-5 overflow-x-auto border-b border-border px-4 [scrollbar-width:none] md:gap-6 md:px-6 [&::-webkit-scrollbar]:hidden">
      {group.tabs.map((t) => (
        <NavLink key={t.to} to={t.to} end={t.end}
                 className={({ isActive }) => cn("flex h-11 shrink-0 items-center border-b-2 text-sm whitespace-nowrap",
                   isActive ? "border-orion-accent font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>
          {t.label}
        </NavLink>
      ))}
    </nav>
  );
}

/** Phones have no sidebar, so sign-out sits at the end of the Settings pages. */
export function PhoneAccountBar() {
  const auth = useAuthStatus();
  const logout = useAuthAction<undefined>("/auth/logout");
  const btn = "inline-flex min-h-11 items-center gap-2 rounded-md border border-border px-3 text-sm";
  if (groupFor(useLocation().pathname)?.to !== "/config") return null;
  return (
    <div className="flex flex-wrap items-center gap-3 border-t border-border px-4 py-4 md:hidden">
      <span className="min-w-0 flex-1 truncate text-sm">{auth.data?.user?.username ?? "Board"}</span>
      {auth.data?.enabled && (
        <button type="button" className={btn} onClick={() => logout.mutate(undefined)}><LogOut className="size-4" /> Sign out</button>
      )}
    </div>
  );
}

export function Sidebar({ onSearch, collapsed = false, onToggle }: {
  onSearch: () => void;
  collapsed?: boolean;
  onToggle?: () => void;
}) {
  const firm = useConfig<{ name: string }>("firm");
  const name = firm.data?.data.name ?? "Orion";
  const auth = useAuthStatus();
  const user = auth.data?.user;
  const logout = useAuthAction<undefined>("/auth/logout");

  const iconBtn = "rounded-md p-1 text-muted-foreground hover:bg-sidebar-accent hover:text-foreground";
  const toggle = onToggle && (
    <button type="button" onClick={onToggle} className={iconBtn}
            aria-label={collapsed ? "Expand sidebar (⌘B)" : "Collapse sidebar (⌘B)"}
            title={collapsed ? "Expand sidebar (⌘B)" : "Collapse sidebar (⌘B)"}>
      {collapsed ? <PanelLeftOpen className="size-4" /> : <PanelLeftClose className="size-4" />}
    </button>
  );

  return (
    <aside className={cn("flex h-full w-full shrink-0 flex-col border-r border-sidebar-border bg-sidebar transition-[width] duration-200",
      collapsed ? "md:w-14" : "md:w-52")}>
      {collapsed ? (
        <div className="flex flex-col items-center gap-2 py-4">
          <OrionMark className="size-7" title={name} />
          {toggle}
          <button type="button" onClick={onSearch} className={iconBtn} aria-label="Search (⌘K)" title="Search (⌘K)">
            <Search className="size-4" />
          </button>
          <AmountsToggle className={iconBtn} />
        </div>
      ) : (
        <div className="flex items-center gap-1 px-4 py-4">
          <OrionMark className="mr-1 size-7" title={name} />
          <span className="min-w-0 flex-1 truncate text-sm font-semibold">{name}</span>
          <button type="button" onClick={onSearch} className={iconBtn} aria-label="Search (⌘K)">
            <Search className="size-4" />
          </button>
          <AmountsToggle className={iconBtn} />
          {toggle}
        </div>
      )}

      <nav aria-label="Main" className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto pb-4 scrollbar-auto-hide">
        <MenuLinks collapsed={collapsed} />
      </nav>

      <div className={cn("flex items-center gap-2 border-t border-sidebar-border py-3", collapsed ? "flex-col px-2" : "px-4")}>
        <span title={collapsed ? user?.username ?? "Board" : undefined} className="grid size-7 place-items-center rounded-full bg-muted font-mono text-[11px] uppercase">
          {initials(user?.username ?? "Board").slice(0, 2) || "BO"}
        </span>
        <span className={cn("min-w-0 flex-1", collapsed && "hidden")}>
          <span className="block truncate text-sm">{user?.username ?? "Board"}</span>
          {user && <span className="block truncate text-[11px] text-muted-foreground">{user.email}</span>}
        </span>
        <ThemeToggle className={iconBtn} />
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
