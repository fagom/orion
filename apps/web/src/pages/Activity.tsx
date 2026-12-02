import { type Activity as ActivityItem, useActivity } from "@/api/client";
import { EmptyState, Page } from "@/components/layout/Layout";
import { timeAgo } from "@/lib/utils";

const ACTION_LABEL: Record<string, string> = {
  "config.created": "created",
  "config.saved": "changed",
  "config.archived": "archived",
  "config.unarchived": "restored",
};

export function ActivityList({ items }: { items: ActivityItem[] }) {
  if (items.length === 0) {
    return <EmptyState title="No activity yet" body="Every change to the firm is recorded here." />;
  }
  return (
    <ul className="divide-y divide-border border-y border-border">
      {items.map((a) => {
        const changed = (a.details.changed as string[] | undefined) ?? [];
        const version = a.details.version as number | undefined;
        return (
          <li key={a.id} className="flex items-baseline gap-3 py-2.5 text-sm">
            <span className="w-16 shrink-0 font-mono text-xs text-muted-foreground">{timeAgo(a.at)}</span>
            <span className="min-w-0 flex-1">
              <span className="text-muted-foreground">
                {a.actor_type}
                {a.actor_id ? `:${a.actor_id}` : ""}
              </span>{" "}
              {ACTION_LABEL[a.action] ?? a.action}{" "}
              <span className="font-mono">
                {a.entity_kind}/{a.entity_key}
              </span>
              {version ? <span className="font-mono text-muted-foreground"> → v{version}</span> : null}
              {changed.length > 0 && (
                <span className="block truncate font-mono text-xs text-muted-foreground">{changed.join(", ")}</span>
              )}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

export function ActivityPage() {
  const activity = useActivity({ limit: 200 });
  return (
    <Page title="Activity">
      <ActivityList items={activity.data ?? []} />
    </Page>
  );
}
