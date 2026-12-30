import { Plus } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import {
  type AgentData,
  useActivity,
  useAgentsStatus,
  useAgentRuns,
  useArchiveConfig,
  useConfig,
  useConfigList,
  useCreateConfig,
  useKind,
} from "@/api/client";
import { ConfigEditor } from "@/components/config/ConfigEditor";
import { EmptyState, Page } from "@/components/layout/Layout";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/select";
import { dollars, PrivateText } from "@/components/trading/Private";
import { cn, initials, timeAgo } from "@/lib/utils";

import { AgentDot, Countdown, statusLabel } from "@/components/trading/Presence";

import { ActivityList } from "./Activity";

export function AgentAvatar({ name, size = "md" }: { name: string; size?: "sm" | "md" | "lg" }) {
  return (
    <span
      className={cn(
        "grid shrink-0 place-items-center rounded-full bg-muted font-mono text-muted-foreground",
        size === "sm" && "size-6 text-[10px]",
        size === "md" && "size-8 text-xs",
        size === "lg" && "size-12 text-sm",
      )}
    >
      {initials(name)}
    </span>
  );
}

export function AgentsPage() {
  const agents = useConfigList<AgentData>("agent");
  const status = useAgentsStatus();
  const live = new Map(status.data?.map((a) => [a.key, a]));
  const [open, setOpen] = useState(false);
  const byKey = new Map(agents.data?.map((a) => [a.key, a.data.name]));

  return (
    <Page
      title="Agents"
      actions={
        <Button size="sm" onClick={() => setOpen(true)}>
          <Plus className="size-4" /> Hire agent
        </Button>
      }
    >
      <div className="divide-y divide-border border-y border-border">
        {agents.data?.map((a) => (
          <Link key={a.key} to={`/agents/${a.key}`} className="flex items-start gap-3 py-3 hover:bg-accent/40 md:items-center md:gap-4">
            <AgentAvatar name={a.data.name} />
            <div className="flex min-w-0 flex-1 flex-col gap-1 md:flex-row md:items-center md:gap-4">
            <div className="min-w-0 md:flex-1">
              <div className="text-sm font-medium">
                {a.data.name}
                {!a.data.enabled && <span className="ml-2 text-xs text-muted-foreground">disabled</span>}
              </div>
              <div className="truncate text-xs text-muted-foreground">
                {a.data.title} · reports to {a.data.reports_to ? byKey.get(a.data.reports_to) ?? a.data.reports_to : "the board"}
              </div>
            </div>
            <span className="flex min-w-0 items-center gap-2 text-xs md:w-64">
              {live.get(a.key) && <AgentDot status={live.get(a.key)!.status} />}
              <span className="truncate text-muted-foreground">
                {live.get(a.key)?.doing?.doing ?? (live.get(a.key) ? statusLabel(live.get(a.key)!.status) : "")}
                {live.get(a.key)?.runs_today ? ` · ${live.get(a.key)!.runs_today} runs today` : ""}
              </span>
            </span>
            <span className="hidden font-mono text-xs text-muted-foreground md:block">{a.data.model}</span>
            <span className="hidden w-16 text-right font-mono text-xs text-muted-foreground md:block">v{a.version}</span>
            <span className="font-mono text-[11px] text-muted-foreground md:hidden">{a.data.model} · v{a.version}</span>
            </div>
          </Link>
        ))}
      </div>
      <NewAgentDialog open={open} onOpenChange={setOpen} />
    </Page>
  );
}

const ROLES = [
  "desk_analyst",
  "cio",
  "risk_officer",
  "journal",
  "strategy_researcher",
  "portfolio_manager",
  "equity_research",
];

function NewAgentDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const create = useCreateConfig("agent");
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [role, setRole] = useState("desk_analyst");
  const key = name.toLowerCase().trim().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Hire an agent</DialogTitle>
        </DialogHeader>
        <div className="flex flex-col gap-3">
          <label className="flex flex-col gap-1.5 text-xs text-muted-foreground">
            Name
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Options Analyst" />
          </label>
          <span className="font-mono text-xs text-muted-foreground">key: {key || "—"}</span>
          <label className="flex flex-col gap-1.5 text-xs text-muted-foreground">
            Role
            <NativeSelect value={role} onChange={(e) => setRole(e.target.value)}>
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {r.replaceAll("_", " ")}
                </option>
              ))}
            </NativeSelect>
          </label>
          <p className="text-xs text-muted-foreground">
            Everything else (model, instructions, authority, budget) is set on the agent's page after hiring.
          </p>
          {create.error && <p className="text-xs text-destructive">{create.error.message}</p>}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            disabled={!key || create.isPending}
            onClick={() =>
              create.mutate(
                { key, data: { name: name.trim(), role, reports_to: "cio" }, note: "hired" },
                {
                  onSuccess: () => {
                    onOpenChange(false);
                    setName("");
                    navigate(`/agents/${key}`);
                  },
                },
              )
            }
          >
            Hire
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function AgentDetailPage() {
  const { key = "" } = useParams();
  const doc = useConfig<AgentData>("agent", key);
  const kind = useKind("agent");
  const audit = useActivity({ kind: "agent", key, limit: 100 });
  const archive = useArchiveConfig("agent", key);
  const navigate = useNavigate();
  const live = useAgentsStatus().data?.find((x) => x.key === key);

  if (doc.isError) return <Page title="Agent"><EmptyState title="Agent not found" body={`No agent with key "${key}".`} /></Page>;
  if (!doc.data || !kind.data) return <Page title="Agent"><p className="text-sm text-muted-foreground">Loading…</p></Page>;
  const a = doc.data.data;

  return (
    <Page
      title={a.name}
      actions={
        <Button
          variant="ghost"
          size="sm"
          onClick={() => archive.mutate(true, { onSuccess: () => navigate("/agents") })}
        >
          Retire
        </Button>
      }
    >
      <div className="mb-8 flex items-start gap-4 md:items-center">
        <AgentAvatar name={a.name} size="lg" />
        <div className="min-w-0">
          <div className="text-lg font-semibold">{a.name}</div>
          <div className="text-sm text-muted-foreground">
            {a.title} · <span className="font-mono">{a.provider}/{a.model}</span> · effort {a.effort}
          </div>
          {live && (
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm">
              <AgentDot status={live.status} />
              <span>{live.doing ? `${live.doing.doing}…` : live.note}</span>
              {live.next && !live.doing && (
                <span className="text-muted-foreground">
                  · next {live.next.includes("T") ? <Countdown to={live.next} /> : live.next}
                </span>
              )}
              <span className="text-muted-foreground">· {live.runs_today} runs today · {dollars(live.cost_today)}</span>
            </div>
          )}
        </div>
      </div>
      <div className="max-w-3xl">
        <ConfigEditor
          doc={doc.data}
          schema={kind.data.schema}
          extraTabs={[
            { value: "runs", label: "Runs", content: <AgentRunsTab agentKey={key} /> },
            {
              value: "audit",
              label: "Audit",
              content: <ActivityList items={audit.data ?? []} />,
            },
          ]}
        />
      </div>
    </Page>
  );
}

function AgentRunsTab({ agentKey }: { agentKey: string }) {
  const runs = useAgentRuns(agentKey);
  if (!runs.data?.length) {
    return <EmptyState title="No runs yet" body="Each time this agent is consulted, its verdict, tokens and cost are recorded here." />;
  }
  return (
    <div className="table-scroll"><table className="w-full text-sm">
      <thead>
        <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
          <th className="py-2 font-medium">When</th>
          <th className="font-medium">Purpose</th>
          <th className="font-medium">Candidate</th>
          <th className="font-medium">Result</th>
          <th className="text-right font-medium">Latency</th>
          <th className="text-right font-medium">Cost</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-border">
        {runs.data.map((r) => (
          <tr key={r.id}>
            <td className="py-2 font-mono text-xs text-muted-foreground">{timeAgo(r.created_at)}</td>
            <td className="text-xs">{r.purpose.replaceAll("_", " ")} <span className="font-mono text-muted-foreground">v{r.agent_version}</span></td>
            <td>
              {r.decision_id ? (
                <Link to={`/decisions/${r.decision_id}`} className="font-mono text-xs hover:underline">
                  {r.symbol} {r.side} {r.setup}
                </Link>
              ) : "—"}
            </td>
            <td className="text-xs">
              {r.status === "failed" ? (
                <span className="text-destructive"><PrivateText text={r.error} /></span>
              ) : (
                String((r.verdict as { action?: string } | null)?.action ?? r.status)
              )}
            </td>
            <td className="text-right font-mono text-xs">{r.latency_ms ?? "—"} ms</td>
            <td className="text-right font-mono text-xs">{dollars(r.cost_usd)}</td>
          </tr>
        ))}
      </tbody>
    </table></div>
  );
}
