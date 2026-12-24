import { Plus } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { useActivity, useArchiveConfig, useConfig, useConfigList, useCreateConfig, useKind } from "@/api/client";
import { ConfigEditor } from "@/components/config/ConfigEditor";
import { EmptyState, Page } from "@/components/layout/Layout";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

import { ActivityList } from "./Activity";

type Desk = { name: string; book: string; enabled: boolean; watchlist: string[]; timeframe: string; setups: string[] };

export function DesksPage() {
  const desks = useConfigList<Desk>("desk");
  const [open, setOpen] = useState(false);
  return (
    <Page
      title="Desks"
      actions={
        <Button size="sm" onClick={() => setOpen(true)}>
          <Plus className="size-4" /> New desk
        </Button>
      }
    >
      {desks.data?.length === 0 && <EmptyState title="No desks" body="Create a desk to start scanning a universe." />}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {desks.data?.map((d) => (
          <Link key={d.key} to={`/desks/${d.key}`} className="flex flex-col gap-2 border border-border p-4 hover:border-orion-accent">
            <div className="flex items-center gap-2">
              <span className="font-medium">{d.data.name}</span>
              <span className="rounded bg-muted px-1.5 font-mono text-[10px] uppercase">{d.data.book}</span>
              {!d.data.enabled && <span className="text-xs text-muted-foreground">disabled</span>}
              <span className="ml-auto font-mono text-xs text-muted-foreground">v{d.version}</span>
            </div>
            <div className="font-mono text-xs text-muted-foreground">
              {d.data.watchlist.length} symbols · {d.data.timeframe} · setups: {d.data.setups.join(", ") || "none"}
            </div>
          </Link>
        ))}
        <CryptoDeskCard />
      </div>
      <NewDeskDialog open={open} onOpenChange={setOpen} />
    </Page>
  );
}

function CryptoDeskCard() {
  const cfg = useConfig<{ enabled: boolean; symbols: string[]; timeframe: string; strategies: string[] }>("crypto");
  const c = cfg.data;
  if (!c) return null;
  return (
    <Link to="/crypto" className="flex flex-col gap-2 border border-border p-4 hover:border-orion-accent">
      <div className="flex items-center gap-2">
        <span className="font-medium">Crypto desk</span>
        <span className="rounded bg-muted px-1.5 font-mono text-[10px] uppercase">crypto</span>
        {!c.data.enabled && <span className="text-xs text-muted-foreground">disabled</span>}
        <span className="ml-auto font-mono text-xs text-muted-foreground">v{c.version}</span>
      </div>
      <div className="font-mono text-xs text-muted-foreground">
        {c.data.symbols.length} perpetuals · {c.data.timeframe} · rules: {c.data.strategies.join(", ")} · around the clock
      </div>
    </Link>
  );
}

function NewDeskDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const create = useCreateConfig("desk");
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const key = name.toLowerCase().trim().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New desk</DialogTitle>
        </DialogHeader>
        <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Bank Nifty Intraday" />
        <span className="font-mono text-xs text-muted-foreground">key: {key || "—"}</span>
        {create.error && <p className="text-xs text-destructive">{create.error.message}</p>}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            disabled={!key || create.isPending}
            onClick={() =>
              create.mutate(
                { key, data: { name: name.trim() }, note: "created" },
                { onSuccess: () => (onOpenChange(false), navigate(`/desks/${key}`)) },
              )
            }
          >
            Create
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function DeskDetailPage() {
  const { key = "" } = useParams();
  const doc = useConfig<Desk>("desk", key);
  const kind = useKind("desk");
  const audit = useActivity({ kind: "desk", key, limit: 100 });
  const archive = useArchiveConfig("desk", key);
  const navigate = useNavigate();
  if (doc.isError) return <Page title="Desk"><EmptyState title="Desk not found" body={`No desk "${key}".`} /></Page>;
  if (!doc.data || !kind.data) return <Page title="Desk"><p className="text-sm text-muted-foreground">Loading…</p></Page>;
  return (
    <Page
      title={doc.data.data.name}
      actions={
        <Button variant="ghost" size="sm" onClick={() => archive.mutate(true, { onSuccess: () => navigate("/desks") })}>
          Close desk
        </Button>
      }
    >
      <div className="max-w-3xl">
        <ConfigEditor
          doc={doc.data}
          schema={kind.data.schema}
          extraTabs={[{ value: "audit", label: "Audit", content: <ActivityList items={audit.data ?? []} /> }]}
        />
      </div>
    </Page>
  );
}
