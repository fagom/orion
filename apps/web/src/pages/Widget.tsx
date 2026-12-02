import { Check, Copy, Smartphone, Trash2 } from "lucide-react";
import { useState } from "react";

import { useCreateWidgetKey, useRevokeWidgetKey, useWidgetKeys } from "@/api/client";
import { Page, SectionTitle } from "@/components/layout/Layout";
import { Button } from "@/components/ui/button";
import { widgetScript } from "@/lib/widgetScript";
import { timeAgo } from "@/lib/utils";

export function WidgetPage() {
  const keys = useWidgetKeys();
  const create = useCreateWidgetKey();
  const revoke = useRevokeWidgetKey();
  const [name, setName] = useState("iPhone widget");
  const [copied, setCopied] = useState(false);
  const script = create.data ? widgetScript(window.location.origin, create.data.key) : null;

  const copy = async () => {
    if (!script) return;
    await navigator.clipboard.writeText(script);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <Page title="Phone widget">
      <p className="mb-6 max-w-2xl text-sm text-muted-foreground">
        Show today's paper P&amp;L, account P&amp;L, open positions and halts on your iPhone home screen, using the free{" "}
        <a href="https://apps.apple.com/app/scriptable/id1405459188" className="text-foreground underline" target="_blank" rel="noreferrer">
          Scriptable
        </a>{" "}
        app. The widget uses its own read-only key: it can read that summary and nothing else, and you can revoke it here.
      </p>

      <SectionTitle>1 · Create a key</SectionTitle>
      <div className="mb-8 flex max-w-xl flex-wrap items-center gap-2">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="h-9 min-w-0 flex-1 rounded-md border border-input bg-transparent px-3 text-sm"
          aria-label="Key name"
        />
        <Button onClick={() => create.mutate(name)} disabled={create.isPending || !name.trim()}>
          <Smartphone className="size-4" /> Create key and script
        </Button>
      </div>

      {script && (
        <>
          <SectionTitle>2 · Copy the script</SectionTitle>
          <p className="mb-2 max-w-2xl text-sm text-muted-foreground">
            The key is inside this script and is shown only now. If you lose it, create a new one.
          </p>
          <div className="mb-3 flex gap-2">
            <Button variant="outline" onClick={copy}>
              {copied ? <Check className="size-4" /> : <Copy className="size-4" />} {copied ? "Copied" : "Copy script"}
            </Button>
          </div>
          <pre className="mb-8 max-h-48 max-w-3xl overflow-auto rounded-md border border-border bg-muted/40 p-3 font-mono text-[11px]">
            {script}
          </pre>
        </>
      )}

      <SectionTitle>{script ? "3 · On your iPhone" : "2 · On your iPhone"}</SectionTitle>
      <ol className="mb-8 max-w-2xl list-decimal space-y-1.5 pl-5 text-sm">
        <li>Install Scriptable from the App Store and open it.</li>
        <li>Tap <b>+</b>, paste the script, and name it <b>Orion</b> (tap the title at the top). Tap ▶ once to check it.</li>
        <li>Long-press the home screen → <b>Edit</b> → <b>Add Widget</b> → <b>Scriptable</b>; pick the small or medium size.</li>
        <li>Long-press the new widget → <b>Edit Widget</b> → Script: <b>Orion</b>. When Interacting: <b>Open URL</b> opens Orion.</li>
      </ol>
      <p className="mb-8 max-w-2xl text-xs text-muted-foreground">
        Small, medium and large sizes each have their own layout; the large one adds desks, agents, recent trades and
        today's P&amp;L curve. iOS decides how often widgets refresh (usually every 5–15 minutes); the widget shows when
        it last updated. After an Orion update that changes the widget, create a new key and paste the new script.
      </p>

      <SectionTitle>Active keys</SectionTitle>
      {keys.data?.length ? (
        <ul className="max-w-2xl divide-y divide-border rounded-md border border-border">
          {keys.data.map((k) => (
            <li key={k.id} className="flex items-center gap-3 px-3 py-2 text-sm">
              <span className="min-w-0 flex-1">
                <span className="block truncate">{k.name}</span>
                <span className="block font-mono text-[11px] text-muted-foreground">
                  {k.prefix}… · created {timeAgo(k.created_at)} · {k.last_used_at ? `used ${timeAgo(k.last_used_at)}` : "never used"}
                </span>
              </span>
              <Button variant="outline" size="sm" onClick={() => revoke.mutate(k.id)} disabled={revoke.isPending}>
                <Trash2 className="size-3.5" /> Revoke
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">No keys yet.</p>
      )}
    </Page>
  );
}
