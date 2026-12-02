import { Link, useParams } from "react-router-dom";

import { type ConfigKind, useActivity, useConfig, useConfigList, useKind, useKinds } from "@/api/client";
import { ConfigEditor } from "@/components/config/ConfigEditor";
import { EmptyState, Page, SectionTitle } from "@/components/layout/Layout";

import { ActivityList } from "./Activity";

const GROUPS: { group: ConfigKind["group"]; title: string }[] = [
  { group: "firm", title: "Firm" },
  { group: "trading", title: "Trading" },
  { group: "setups", title: "Setups" },
  { group: "agents", title: "Agents" },
  { group: "system", title: "System" },
];

function hrefFor(k: ConfigKind) {
  if (k.kind === "agent") return "/agents";
  if (k.kind === "desk") return "/desks";
  return `/config/${k.kind}`;
}

export function ConfigIndexPage({ only }: { only?: ConfigKind["group"][] }) {
  const kinds = useKinds();
  return (
    <Page title={only?.includes("system") && only.length === 1 ? "Settings" : "Config"}>
      <p className="mb-8 max-w-2xl text-sm text-muted-foreground">
        Everything the firm does is driven by these settings. Every save creates a new version you can diff and
        restore, and every trade decision records the versions it used.
      </p>
      {GROUPS.filter((g) => !only || only.includes(g.group)).map((g) => {
        const items = kinds.data?.filter((k) => k.group === g.group) ?? [];
        if (items.length === 0) return null;
        return (
          <div key={g.group} className="mb-8">
            <SectionTitle>{g.title}</SectionTitle>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
              {items.map((k) => (
                <Link key={k.kind} to={hrefFor(k)} className="flex flex-col gap-1 border border-border p-4 hover:border-orion-accent">
                  <span className="text-sm font-medium">{k.title}</span>
                  <span className="text-xs text-muted-foreground">{k.description}</span>
                  <span className="mt-1 font-mono text-[10px] text-muted-foreground">
                    {Object.keys(k.schema.properties ?? {}).length} settings
                  </span>
                </Link>
              ))}
            </div>
          </div>
        );
      })}
    </Page>
  );
}

/** Any collection kind without a dedicated page (e.g. contract specs): list its entities. */
function CollectionList({ kind }: { kind: ConfigKind }) {
  const list = useConfigList<Record<string, unknown>>(kind.kind);
  const fields = Object.keys(kind.schema.properties ?? {}).slice(0, 4);
  return (
    <Page title={kind.title}>
      <p className="mb-6 max-w-2xl text-sm text-muted-foreground">{kind.description}</p>
      <div className="table-scroll"><table className="w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left font-mono text-[10px] tracking-widest text-muted-foreground uppercase">
            <th className="py-2 font-medium">Key</th>
            {fields.map((f) => (
              <th key={f} className="font-medium">{kind.schema.properties?.[f]?.["x-orion-label"] ?? f}</th>
            ))}
            <th className="text-right font-medium">Version</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {list.data?.map((d) => (
            <tr key={d.key} className="hover:bg-accent/40">
              <td className="py-2">
                <Link to={`/config/${kind.kind}/${d.key}`} className="font-mono hover:underline">{d.key}</Link>
              </td>
              {fields.map((f) => (
                <td key={f} className="font-mono text-xs">{String(d.data[f] ?? "—")}</td>
              ))}
              <td className="text-right font-mono text-xs text-muted-foreground">v{d.version}</td>
            </tr>
          ))}
        </tbody>
      </table></div>
    </Page>
  );
}

export function ConfigEntityPage() {
  const { kind = "", key = "" } = useParams();
  const meta = useKind(kind);
  const doc = useConfig(kind, key);
  const audit = useActivity({ kind, key, limit: 100 });
  if (doc.isError) return <Page title="Config"><EmptyState title="Not found" body={`No ${kind} "${key}".`} /></Page>;
  if (!meta.data || !doc.data) return <Page title="Config"><p className="text-sm text-muted-foreground">Loading…</p></Page>;
  return (
    <Page title={`${meta.data.title} · ${key}`}>
      <div className="max-w-3xl">
        <ConfigEditor
          key={`${kind}/${key}`}
          doc={doc.data}
          schema={meta.data.schema}
          extraTabs={[{ value: "audit", label: "Audit", content: <ActivityList items={audit.data ?? []} /> }]}
        />
      </div>
    </Page>
  );
}

export function ConfigKindPage() {
  const { kind = "" } = useParams();
  const meta = useKind(kind);
  if (meta.data && !meta.data.singleton) return <CollectionList kind={meta.data} />;
  return <SingletonPage kind={kind} />;
}

function SingletonPage({ kind }: { kind: string }) {
  const meta = useKind(kind);
  const doc = useConfig(kind, "default");
  const audit = useActivity({ kind, key: "default", limit: 100 });

  if (meta.isSuccess && !meta.data) {
    return <Page title="Config"><EmptyState title="Unknown setting" body={`There is no "${kind}" configuration.`} /></Page>;
  }
  if (!meta.data || !doc.data) return <Page title="Config"><p className="text-sm text-muted-foreground">Loading…</p></Page>;

  return (
    <Page title={meta.data.title}>
      <p className="mb-6 max-w-2xl text-sm text-muted-foreground">{meta.data.description}</p>
      <div className="max-w-3xl">
        <ConfigEditor
          key={kind}
          doc={doc.data}
          schema={meta.data.schema}
          extraTabs={[{ value: "audit", label: "Audit", content: <ActivityList items={audit.data ?? []} /> }]}
        />
      </div>
    </Page>
  );
}
