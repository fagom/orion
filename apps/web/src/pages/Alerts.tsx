import { BellOff, BellRing, Send, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { type ConfigDoc, useConfig, useConfigList, usePushAction, usePushDevices, useSaveConfig } from "@/api/client";
import { Page, SectionTitle } from "@/components/layout/Layout";
import { Button } from "@/components/ui/button";
import { ToggleSwitch } from "@/components/ui/toggle-switch";
import { currentSubscription, deviceLabel, needsHomeScreen, pushSupported, subscribe } from "@/lib/push";
import { timeAgo } from "@/lib/utils";

type Alerts = { enabled: boolean; desks: string[]; on_entry: boolean; on_exit: boolean; on_halt: boolean };

function Row({ label, help, checked, onChange, disabled }: {
  label: string; help?: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean;
}) {
  return (
    <label className="flex items-center gap-3 py-2.5">
      <span className="min-w-0 flex-1">
        <span className="block text-sm">{label}</span>
        {help && <span className="block text-xs text-muted-foreground">{help}</span>}
      </span>
      <ToggleSwitch checked={checked} onCheckedChange={onChange} disabled={disabled} aria-label={label} />
    </label>
  );
}

function ThisDevice() {
  const action = usePushAction();
  const [endpoint, setEndpoint] = useState<string | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    void currentSubscription().then((s) => setEndpoint(s?.endpoint ?? null));
  }, []);

  if (!pushSupported() || needsHomeScreen()) {
    return (
      <div className="rounded-md border border-border bg-card p-4 text-sm">
        {needsHomeScreen() ? (
          <>
            <p className="font-medium">Add Orion to your Home Screen first</p>
            <p className="mt-1 text-muted-foreground">
              iPhone only allows alerts for web apps opened from the Home Screen: in Safari tap Share →{" "}
              <b>Add to Home Screen</b>, open Orion from the new icon, and come back to this page.
            </p>
          </>
        ) : (
          <p className="text-muted-foreground">This browser doesn't support push notifications.</p>
        )}
      </div>
    );
  }

  const on = async () => {
    setBusy(true);
    setError(null);
    try {
      const key = (await action.mutateAsync({ path: "key", method: "GET" })).public_key as string;
      const sub = await subscribe(key);
      await action.mutateAsync({ path: "subscribe", body: { ...sub, label: deviceLabel() } });
      setEndpoint(sub.endpoint ?? null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const off = async () => {
    setBusy(true);
    const s = await currentSubscription();
    if (s) {
      await action.mutateAsync({ path: "unsubscribe", body: { endpoint: s.endpoint } }).catch(() => undefined);
      await s.unsubscribe();
    }
    setEndpoint(null);
    setBusy(false);
  };

  return (
    <div className="rounded-md border border-border bg-card p-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="min-w-0 flex-1 text-sm">
          <span className="block font-medium">{deviceLabel()}</span>
          <span className="block text-xs text-muted-foreground">
            {endpoint ? "Alerts are on for this device." : "Alerts are off for this device."}
          </span>
        </span>
        {endpoint ? (
          <>
            <Button variant="outline" onClick={() => action.mutate({ path: "test" })} disabled={action.isPending}>
              <Send className="size-4" /> Send test
            </Button>
            <Button variant="outline" onClick={off} disabled={busy}>
              <BellOff className="size-4" /> Turn off here
            </Button>
          </>
        ) : (
          <Button onClick={on} disabled={busy || endpoint === undefined}>
            <BellRing className="size-4" /> Turn on alerts here
          </Button>
        )}
      </div>
      {(error || action.error) && (
        <p className="mt-2 text-xs text-pnl-down">{error ?? (action.error as Error).message}</p>
      )}
    </div>
  );
}

export function AlertsPage() {
  const cfg = useConfig<Alerts>("alerts");
  const desks = useConfigList<{ name: string; enabled: boolean; book: string }>("desk");
  const save = useSaveConfig("alerts", "default");
  const devices = usePushDevices();
  const remove = usePushAction();
  const doc = cfg.data as ConfigDoc<Alerts> | undefined;
  const a = doc?.data;

  const set = (patch: Partial<Alerts>, note: string) => {
    if (!doc || !a) return;
    save.mutate({ data: { ...a, ...patch }, base_version: doc.version, note });
  };
  const toggleDesk = (key: string, on: boolean) =>
    set({ desks: on ? [...new Set([...(a?.desks ?? []), key])] : (a?.desks ?? []).filter((k) => k !== key) },
      `${on ? "Alerts on" : "Alerts off"} for ${key}`);

  return (
    <Page title="Alerts">
      <p className="mb-6 max-w-2xl text-sm text-muted-foreground">
        A notification on your phone when a desk opens or closes a paper trade, and when the account guard halts the
        day. Tap a notification to open the trade.
      </p>

      <SectionTitle>This device</SectionTitle>
      <div className="mb-8 max-w-2xl"><ThisDevice /></div>

      <SectionTitle>What to send</SectionTitle>
      {a ? (
        <div className="mb-8 max-w-2xl divide-y divide-border rounded-md border border-border bg-card px-4">
          <Row label="All alerts" help="Master switch: off silences everything below." checked={a.enabled}
            onChange={(v) => set({ enabled: v }, v ? "Alerts on" : "Alerts off")} disabled={save.isPending} />
          {(desks.data ?? []).filter((d) => !d.archived && d.data.book !== "longterm").map((d) => (
            <Row key={d.key} label={d.data.name} help={d.data.enabled ? undefined : "Desk is disabled"}
              checked={a.desks.includes(d.key)} onChange={(v) => toggleDesk(d.key, v)}
              disabled={save.isPending || !a.enabled} />
          ))}
          <Row label="When a trade opens" checked={a.on_entry} onChange={(v) => set({ on_entry: v }, "Entry alerts")}
            disabled={save.isPending || !a.enabled} />
          <Row label="When a trade closes" help="Stop, target, trail, square-off" checked={a.on_exit}
            onChange={(v) => set({ on_exit: v }, "Exit alerts")} disabled={save.isPending || !a.enabled} />
          <Row label="When trading halts for the day" checked={a.on_halt}
            onChange={(v) => set({ on_halt: v }, "Halt alerts")} disabled={save.isPending || !a.enabled} />
        </div>
      ) : (
        <p className="mb-8 text-sm text-muted-foreground">Loading…</p>
      )}
      {save.error && <p className="-mt-6 mb-6 text-xs text-pnl-down">{(save.error as Error).message}</p>}

      <SectionTitle>Devices with alerts on</SectionTitle>
      {devices.data?.length ? (
        <ul className="max-w-2xl divide-y divide-border rounded-md border border-border">
          {devices.data.map((d) => (
            <li key={d.id} className="flex items-center gap-3 px-3 py-2 text-sm">
              <span className="min-w-0 flex-1">
                <span className="block truncate">{d.label ?? "Device"}</span>
                <span className="block text-[11px] text-muted-foreground">
                  added {timeAgo(d.created_at)} · {d.last_sent_at ? `last alert ${timeAgo(d.last_sent_at)}` : "no alerts yet"}
                  {d.failures ? ` · ${d.failures} failed` : ""}
                </span>
              </span>
              <Button variant="outline" size="sm" onClick={() => remove.mutate({ path: `devices/${d.id}`, method: "DELETE" })}>
                <Trash2 className="size-3.5" /> Remove
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">None yet.</p>
      )}
    </Page>
  );
}
