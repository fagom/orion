import { useEffect, useState } from "react";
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

import { Sidebar } from "./Sidebar";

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
      <CommandInput placeholder="Jump to an agent, desk or setting…" />
      <CommandList>
        <CommandEmpty>No matches.</CommandEmpty>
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
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((o) => !o);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <TooltipProvider delayDuration={200}>
      <AppearanceSync />
      <div className="flex h-screen overflow-hidden bg-background text-foreground">
        <Sidebar onSearch={() => setPaletteOpen(true)} />
        <main id="main-content" className="min-w-0 flex-1 overflow-y-auto scrollbar-auto-hide">
          <HaltBanner />
          <Outlet />
        </main>
      </div>
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
    </TooltipProvider>
  );
}

export function PageHeader({ title, actions }: { title: string; actions?: React.ReactNode }) {
  useEffect(() => {
    document.title = title === "Dashboard" ? "Orion" : `${title} · Orion`;
  }, [title]);
  return (
    <header className="sticky top-0 z-10 flex h-14 items-center gap-3 border-b border-border bg-background/95 px-6 backdrop-blur">
      <h1 className="text-sm font-semibold tracking-[var(--tracking-label)] uppercase">{title}</h1>
      <div className="flex-1" />
      {actions}
    </header>
  );
}

export function Page({ title, actions, children }: { title: string; actions?: React.ReactNode; children: React.ReactNode }) {
  return (
    <>
      <PageHeader title={title} actions={actions} />
      <div className="px-6 py-6">{children}</div>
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
