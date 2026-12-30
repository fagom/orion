import { Link } from "react-router-dom";

import { type AgentData, type ConfigDoc, useConfigList } from "@/api/client";
import { Page } from "@/components/layout/Layout";

import { AgentAvatar } from "./Agents";

type Node = { doc: ConfigDoc<AgentData>; children: Node[] };

function buildTree(agents: ConfigDoc<AgentData>[]): Node[] {
  const nodes = new Map(agents.map((a) => [a.key, { doc: a, children: [] as Node[] }]));
  const roots: Node[] = [];
  for (const node of nodes.values()) {
    const parent = node.doc.data.reports_to ? nodes.get(node.doc.data.reports_to) : undefined;
    if (parent && parent !== node) parent.children.push(node);
    else roots.push(node);
  }
  return roots;
}

/** Agents without reports first, so the taller cells (an agent with their own team) end the grid. */
const leavesFirst = (nodes: Node[]) => [...nodes].sort((a, b) => Math.min(a.children.length, 1) - Math.min(b.children.length, 1));

function AgentCard({ doc }: { doc: ConfigDoc<AgentData> }) {
  const a = doc.data;
  return (
    <Link
      to={`/agents/${doc.key}`}
      className="flex w-full min-w-0 flex-col items-center gap-0.5 rounded-lg border border-border bg-card px-2 py-2 text-center hover:border-orion-accent md:gap-1 md:py-2"
    >
      <span className="hidden md:block"><AgentAvatar name={a.name} /></span>
      <span className="text-[13px] leading-tight font-medium md:text-sm">{a.name}</span>
      <span className="text-[11px] leading-tight text-muted-foreground md:text-xs">{a.title}</span>
      <span className="hidden max-w-full truncate font-mono text-[10px] text-muted-foreground md:block">{a.model}</span>
    </Link>
  );
}

/** One agent with everyone below them stacked underneath, joined by a line. */
function Branch({ node }: { node: Node }) {
  return (
    <li className="flex min-w-0 flex-col items-center">
      <AgentCard doc={node.doc} />
      {node.children.length > 0 && (
        <>
          <span className="h-2 w-px bg-border" />
          <ul className="w-full space-y-2">
            {node.children.map((c) => <Branch key={c.doc.key} node={c} />)}
          </ul>
        </>
      )}
    </li>
  );
}

/** The top of the firm, with direct reports in a grid that wraps to the width of the screen. */
function Team({ node }: { node: Node }) {
  return (
    <li className="flex flex-col items-center">
      <div className="w-44 md:w-52"><AgentCard doc={node.doc} /></div>
      {node.children.length > 0 && (
        <>
          <span className="h-3 w-px bg-border md:h-4" />
          <ul className="grid w-full grid-cols-2 items-start gap-2 rounded-lg border border-border p-2 md:grid-cols-[repeat(auto-fit,minmax(10.5rem,1fr))] md:p-3">
            {leavesFirst(node.children).map((c) => <Branch key={c.doc.key} node={c} />)}
          </ul>
        </>
      )}
    </li>
  );
}

export function OrgPage() {
  const agents = useConfigList<AgentData>("agent");
  const roots = buildTree(agents.data ?? []);
  return (
    <Page title="Org">
      <p className="mb-4 text-sm text-muted-foreground md:mb-6">
        Reporting lines come from each agent's <span className="font-mono">reports_to</span> setting. Change them on the
        agent's page.
      </p>
      <ul className="space-y-6">
        {roots.map((r) => <Team key={r.doc.key} node={r} />)}
      </ul>
    </Page>
  );
}
