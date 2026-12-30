/**
 * The editor every config entity gets: Settings (schema form), Advanced
 * (raw YAML, like Paperclip's agent Advanced tab) and Versions (history,
 * diff, restore). Saves are optimistic-concurrency checked: a stale save
 * returns 409 and the user is asked to reload.
 */
import { History, RotateCcw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import YAML from "yaml";

import {
  ApiError,
  type ConfigDoc,
  type ConfigVersion,
  type FieldError,
  type JsonSchema,
  useRestoreConfig,
  useSaveConfig,
  useVersions,
} from "@/api/client";
import { SchemaForm } from "@/components/schema-form/SchemaForm";
import { Private } from "@/components/trading/Private";
import { isMoneyKey } from "@/lib/privacy";
import { sameValue } from "@/components/schema-form/schema-utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { cn, timeAgo } from "@/lib/utils";

type Props = {
  doc: ConfigDoc;
  schema: JsonSchema;
  /** Extra tabs rendered before Advanced (e.g. an agent's Audit tab). */
  extraTabs?: { value: string; label: string; content: React.ReactNode }[];
};

export function ConfigEditor({ doc, schema, extraTabs = [] }: Props) {
  // `baseline` is the saved version the draft was started from.
  const [baseline, setBaseline] = useState<ConfigDoc>(doc);
  const [draft, setDraft] = useState<Record<string, unknown>>(doc.data);
  const [note, setNote] = useState("");
  const [errors, setErrors] = useState<FieldError[]>([]);
  const [conflict, setConflict] = useState<string | null>(null);
  const save = useSaveConfig(doc.kind, doc.key);

  const hasChanges = !sameValue(draft, baseline.data);

  // A newer version arrived (restore, another tab, an agent): adopt it unless the user is mid-edit.
  useEffect(() => {
    if (doc.version !== baseline.version && !hasChanges) {
      setBaseline(doc);
      setDraft(doc.data);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc.version, doc.key]);

  const submit = () => {
    setErrors([]);
    setConflict(null);
    save.mutate(
      { data: draft, base_version: baseline.version, note: note || undefined },
      {
        onSuccess: (saved) => {
          setBaseline(saved);
          setDraft(saved.data);
          setNote("");
        },
        onError: (err) => {
          if (err instanceof ApiError && err.status === 409) setConflict(err.message);
          else if (err instanceof ApiError && err.status === 422) setErrors(err.fieldErrors);
          else setErrors([{ loc: [], msg: err.message, type: "error" }]);
        },
      },
    );
  };

  const reload = () => {
    setBaseline(doc);
    setDraft(doc.data);
    setConflict(null);
    setErrors([]);
  };

  return (
    <div className="flex flex-col">
      <Tabs defaultValue="settings">
        <TabsList variant="line" className="mb-6 w-full justify-start overflow-x-auto overflow-y-hidden [scrollbar-width:none] md:w-fit md:overflow-visible">
          <TabsTrigger value="settings">Settings</TabsTrigger>
          {extraTabs.map((t) => (
            <TabsTrigger key={t.value} value={t.value}>
              {t.label}
            </TabsTrigger>
          ))}
          <TabsTrigger value="advanced">Advanced</TabsTrigger>
          <TabsTrigger value="versions">
            Versions <span className="ml-1 font-mono text-xs text-muted-foreground">v{doc.version}</span>
          </TabsTrigger>
        </TabsList>

        <TabsContent value="settings">
          <SchemaForm schema={schema} value={draft} onChange={setDraft} errors={errors} baseline={baseline.data} />
        </TabsContent>
        {extraTabs.map((t) => (
          <TabsContent key={t.value} value={t.value}>
            {t.content}
          </TabsContent>
        ))}
        <TabsContent value="advanced">
          <YamlTab value={draft} onChange={setDraft} errors={errors} />
        </TabsContent>
        <TabsContent value="versions">
          <VersionsTab doc={doc} />
        </TabsContent>
      </Tabs>

      {(hasChanges || conflict) && (
        <div className="sticky bottom-0 mt-8 flex items-center gap-3 border-t border-border bg-background/95 py-4 backdrop-blur">
          {conflict ? (
            <>
              <p className="flex-1 text-sm text-destructive">
                {conflict}. Reload to see the latest version, then re-apply your change.
              </p>
              <Button variant="outline" onClick={reload}>
                Reload latest
              </Button>
            </>
          ) : (
            <>
              <span className="text-sm text-muted-foreground">Unsaved changes</span>
              <Input
                className="max-w-xs"
                placeholder="Note for this version (optional)"
                value={note}
                onChange={(e) => setNote(e.target.value)}
              />
              <div className="flex-1" />
              <Button variant="ghost" onClick={reload} disabled={save.isPending}>
                Discard
              </Button>
              <Button onClick={submit} disabled={save.isPending}>
                {save.isPending ? "Saving…" : `Save as v${baseline.version + 1}`}
              </Button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

function YamlTab({
  value,
  onChange,
  errors,
}: {
  value: Record<string, unknown>;
  onChange: (v: Record<string, unknown>) => void;
  errors: FieldError[];
}) {
  const serialized = useMemo(() => YAML.stringify(value), [value]);
  const [text, setText] = useState(serialized);
  const [parseError, setParseError] = useState<string | null>(null);

  useEffect(() => {
    // Keep the editor in sync when the form changes, unless the YAML is mid-edit and invalid.
    if (!parseError) setText(serialized);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serialized]);

  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-muted-foreground">
        Edit the raw configuration. It is validated against the same schema as the form before it is saved.
      </p>
      <Textarea
        aria-label="YAML configuration"
        className={cn("min-h-[28rem] font-mono text-xs leading-5", Object.keys(value).some(isMoneyKey) && "private")}
        spellCheck={false}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          try {
            const parsed = YAML.parse(e.target.value);
            if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
              throw new Error("The document must be a mapping of field: value");
            }
            setParseError(null);
            onChange(parsed as Record<string, unknown>);
          } catch (err) {
            setParseError((err as Error).message);
          }
        }}
      />
      {parseError && <p className="text-xs text-destructive">YAML error: {parseError}</p>}
      {errors.map((e) => (
        <p key={`${e.loc.join(".")}:${e.msg}`} className="font-mono text-xs text-destructive">
          {e.loc.join(".") || "document"}: {e.msg}
        </p>
      ))}
    </div>
  );
}

function VersionsTab({ doc }: { doc: ConfigDoc }) {
  const versions = useVersions(doc.kind, doc.key);
  const restore = useRestoreConfig(doc.kind, doc.key);
  const [selected, setSelected] = useState<number | null>(null);
  const list = versions.data ?? [];
  const current = list.find((v) => v.version === doc.version);
  const chosen = list.find((v) => v.version === selected) ?? list[1] ?? list[0];

  if (versions.isLoading) return <p className="text-sm text-muted-foreground">Loading history…</p>;

  return (
    <div className="grid grid-cols-[18rem_1fr] gap-6">
      <ol className="flex flex-col gap-1">
        {list.map((v) => (
          <li key={v.version}>
            <button
              type="button"
              onClick={() => setSelected(v.version)}
              className={cn(
                "flex w-full flex-col gap-0.5 rounded-md px-3 py-2 text-left hover:bg-accent",
                chosen?.version === v.version && "bg-accent",
              )}
            >
              <span className="flex items-center gap-2 text-sm">
                <span className="font-mono">v{v.version}</span>
                {v.version === doc.version && (
                  <span className="rounded bg-orion-accent/15 px-1.5 text-[10px] uppercase text-orion-accent">active</span>
                )}
              </span>
              <span className="text-xs text-muted-foreground">
                {v.author_type}
                {v.author_id ? `:${v.author_id}` : ""} · {timeAgo(v.created_at)}
              </span>
              {v.note && <span className="truncate text-xs text-muted-foreground">{v.note}</span>}
            </button>
          </li>
        ))}
      </ol>
      <div className="flex flex-col gap-4">
        {chosen && current && (
          <>
            <div className="flex items-center gap-3">
              <History className="size-4 text-muted-foreground" />
              <span className="text-sm">
                Changes from <span className="font-mono">v{chosen.version}</span> to the active{" "}
                <span className="font-mono">v{current.version}</span>
              </span>
              <div className="flex-1" />
              {chosen.version !== doc.version && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={restore.isPending}
                  onClick={() => restore.mutate({ version: chosen.version, base_version: doc.version })}
                >
                  <RotateCcw className="size-3.5" /> Restore v{chosen.version}
                </Button>
              )}
            </div>
            {restore.error && <p className="text-xs text-destructive">{restore.error.message}</p>}
            <VersionDiff from={chosen} to={current} />
          </>
        )}
      </div>
    </div>
  );
}

function VersionDiff({ from, to }: { from: ConfigVersion; to: ConfigVersion }) {
  const keys = [...new Set([...Object.keys(from.data), ...Object.keys(to.data)])].filter(
    (k) => !sameValue(from.data[k], to.data[k]),
  );
  if (from.version === to.version) return <p className="text-sm text-muted-foreground">This is the active version.</p>;
  if (keys.length === 0) return <p className="text-sm text-muted-foreground">No differences.</p>;
  const show = (k: string, v: unknown) => {
    const text = typeof v === "string" ? v : JSON.stringify(v);
    return isMoneyKey(k) ? <Private>{text}</Private> : text;
  };
  return (
    <div className="overflow-hidden rounded-md border border-border">
      {keys.map((k) => (
        <div key={k} className="grid grid-cols-[12rem_1fr] border-b border-border text-xs last:border-b-0">
          <div className="bg-muted/40 px-3 py-2 font-mono">{k}</div>
          <div className="flex flex-col gap-1 px-3 py-2 font-mono">
            <span className="whitespace-pre-wrap break-all text-[var(--pnl-down)]">− {show(k, from.data[k])}</span>
            <span className="whitespace-pre-wrap break-all text-[var(--pnl-up)]">+ {show(k, to.data[k])}</span>
          </div>
        </div>
      ))}
    </div>
  );
}
