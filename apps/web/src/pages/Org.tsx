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

function OrgNode({ node }: { node: Node }) {
  const a = node.doc.data;
  return (
    <li className="flex flex-col items-center">
      <Link
        to={`/agents/${node.doc.key}`}
        className="flex w-52 flex-col items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-3 text-center hover:border-orion-accent"
      >
        <AgentAvatar name={a.name} />
        <span className="text-sm font-medium">{a.name}</span>
        <span className="text-xs text-muted-foreground">{a.title}</span>
        <span className="font-mono text-[10px] text-muted-foreground">{a.model}</span>
      </Link>
      {node.children.length > 0 && (
        <>
          <span className="h-5 w-px bg-border" />
          <ul className="relative flex gap-4 border-t border-border pt-5">
            {node.children.map((c) => (
              <OrgNode key={c.doc.key} node={c} />
            ))}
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
      <p className="mb-6 text-sm text-muted-foreground">
        Reporting lines come from each agent's <span className="font-mono">reports_to</span> setting. Change them on the
        agent's page.
      </p>
      <div className="overflow-x-auto pb-6">
        <ul className="flex min-w-max justify-center gap-8">
          {roots.map((r) => (
            <OrgNode key={r.doc.key} node={r} />
          ))}
        </ul>
      </div>
    </Page>
  );
}
