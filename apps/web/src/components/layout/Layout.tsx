import { useEffect, useState } from "react";
import { Search } from "lucide-react";
import { Outlet, useNavigate } from "react-router-dom";

import { useConfig, useConfigList, useKinds } from "@/api/client";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { HaltBanner } from "@/components/trading/AccountGuard";
import { TooltipProvider } from "@/components/ui/tooltip";
import { OrionMark } from "@/components/brand/Logo";

import { toggleAmountsHidden } from "@/lib/privacy";

import { NAV } from "./nav";
import { AmountsToggle, BottomNav, PhoneAccountBar, SectionTabs, Sidebar, ThemeToggle, useSidebarCollapsed } from "./Sidebar";

/** Applies Settings > Appearance (theme + accent) at runtime. */
function AppearanceSync() {
  const appearance = useConfig<{ theme: string; accent: string }>("appearance");
  const theme = appearance.data?.data.theme ?? "dark";
  const accent = appearance.data?.data.accent;
  useEffect(() => {
    const root = document.documentElement;
    const dark = theme === "dark" || (theme === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
    root.classList.toggle("dark", dark);
    if (accent) root.style.setProperty("--orion-accent", accent);
  }, [theme, accent]);
  return null;
}

function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const navigate = useNavigate();
  const agents = useConfigList<{ name: string }>("agent");
  const desks = useConfigList<{ name: string }>("desk");
  const kinds = useKinds();
  const go = (to: string) => {
    onOpenChange(false);
    navigate(to);
  };
  return (
    <CommandDialog open={open} onOpenChange={onOpenChange}>
      <CommandInput placeholder="Jump to a page, agent, desk or setting…" />
      <CommandList>
        <CommandEmpty>No matches.</CommandEmpty>
        <CommandGroup heading="Pages">
          {NAV.flatMap((g) => g.tabs.map((t) => (
            <CommandItem key={t.to} value={`${g.label} ${t.label} page`} onSelect={() => go(t.to)}>
              {t.label}
              {t.label !== g.label && <span className="text-muted-foreground">{g.label}</span>}
            </CommandItem>
          )))}
          <CommandItem value="Old dashboard page" onSelect={() => go("/dashboard")}>Old dashboard</CommandItem>
        </CommandGroup>
        <CommandGroup heading="Agents">
          {agents.data?.map((a) => (
            <CommandItem key={a.key} onSelect={() => go(`/agents/${a.key}`)}>
              {a.data.name}
            </CommandItem>
          ))}
        </CommandGroup>
        <CommandGroup heading="Desks">
          {desks.data?.map((d) => (
            <CommandItem key={d.key} onSelect={() => go(`/desks/${d.key}`)}>
              {d.data.name}
            </CommandItem>
          ))}
        </CommandGroup>
        <CommandGroup heading="Settings">
          {kinds.data
            ?.filter((k) => k.singleton)
            .map((k) => (
              <CommandItem key={k.kind} onSelect={() => go(`/config/${k.kind}`)}>
                {k.title}
              </CommandItem>
            ))}
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  );
}

export function Layout() {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [collapsed, toggleSidebar] = useSidebarCollapsed();
  const firm = useConfig<{ name: string }>("firm");
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((o) => !o);
      }
      // By key code: ⌥H types "˙" on a Mac.
      if (e.altKey && !e.metaKey && !e.ctrlKey && e.code === "KeyH" && !(e.target as HTMLElement).closest("input, textarea")) {
        e.preventDefault();
        toggleAmountsHidden();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <TooltipProvider delayDuration={200}>
      <AppearanceSync />
      <div className="flex h-dvh flex-col overflow-hidden bg-background text-foreground md:flex-row">
        {/* Phones: a slim top bar, and the menus along the bottom. */}
        <header className="flex h-[calc(3rem+env(safe-area-inset-top))] shrink-0 items-center gap-2 border-b border-border bg-sidebar pt-[env(safe-area-inset-top)] pr-2 pl-4 md:hidden">
          <OrionMark className="size-6" />
          <span className="min-w-0 flex-1 truncate text-sm font-semibold">{firm.data?.data.name ?? "Orion"}</span>
          <ThemeToggle iconClass="size-5" className="grid size-10 place-items-center rounded-md text-muted-foreground hover:text-foreground" />
          <AmountsToggle iconClass="size-5" className="grid size-10 place-items-center rounded-md text-muted-foreground hover:text-foreground" />
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            className="grid size-10 place-items-center rounded-md text-muted-foreground hover:text-foreground"
            aria-label="Search"
          >
            <Search className="size-5" />
          </button>
        </header>
        <div className="hidden md:flex">
          <Sidebar onSearch={() => setPaletteOpen(true)} collapsed={collapsed} onToggle={toggleSidebar} />
        </div>
        <main id="main-content" className="min-h-0 min-w-0 flex-1 overflow-y-auto scrollbar-auto-hide">
          <HaltBanner />
          <SectionTabs />
          <Outlet />
          <PhoneAccountBar />
        </main>
        <BottomNav />
      </div>
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
    </TooltipProvider>
  );
}

export function PageHeader({ title, actions }: { title: string; actions?: React.ReactNode }) {
  useEffect(() => {
    document.title = title === "Overview" ? "Orion" : `${title} · Orion`;
  }, [title]);
  return (
    <header className="sticky top-0 z-30 flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 border-b border-border bg-background/95 px-4 py-2 backdrop-blur md:px-6">
      <h1 className="min-w-0 truncate text-sm font-semibold tracking-[var(--tracking-label)] uppercase">{title}</h1>
      <div className="flex-1" />
      {actions}
    </header>
  );
}

export function Page({ title, actions, children }: { title: string; actions?: React.ReactNode; children: React.ReactNode }) {
  return (
    <>
      <PageHeader title={title} actions={actions} />
      <div className="px-4 py-4 md:px-6 md:py-6">{children}</div>
    </>
  );
}

export function SectionTitle({ children }: { children: string }) {
  return (
    <h2 className="mb-3 font-mono text-xs font-medium tracking-[var(--tracking-eyebrow)] text-muted-foreground uppercase">
      {children}
    </h2>
  );
}

export function EmptyState({ title, body, action }: { title: string; body: string; action?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-2 rounded-md border border-dashed border-border px-6 py-10">
      <p className="text-sm font-medium">{title}</p>
      <p className="max-w-xl text-sm text-muted-foreground">{body}</p>
      {action}
    </div>
  );
}
