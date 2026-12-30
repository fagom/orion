import { Plus, X } from "lucide-react";
import { useState } from "react";

import { type JsonSchema, searchSymbols, useConfigList } from "@/api/client";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { ToggleSwitch } from "@/components/ui/toggle-switch";
import { isMoneyKey } from "@/lib/privacy";
import { cn } from "@/lib/utils";

import { baseType, enumOf, isNullable, widgetOf } from "./schema-utils";

type Props = {
  id: string;
  name: string;
  prop: JsonSchema;
  value: unknown;
  onChange: (v: unknown) => void;
  disabled?: boolean;
  invalid?: boolean;
};

export function FieldInput(props: Props) {
  switch (widgetOf(props.prop)) {
    case "toggle":
      return (
        <ToggleSwitch
          id={props.id}
          checked={Boolean(props.value)}
          onCheckedChange={props.onChange}
          disabled={props.disabled}
        />
      );
    case "select":
      return <SelectField {...props} />;
    case "slider":
      return <SliderField {...props} />;
    case "number":
      return <NumberField {...props} />;
    case "textarea":
      return <TextField {...props} multiline rows={3} />;
    case "prompt-editor":
      return <TextField {...props} multiline rows={14} mono />;
    case "time":
      return <TextField {...props} type="time" />;
    case "cron":
      return <TextField {...props} mono placeholder="m h dom mon dow (IST)" />;
    case "color":
      return <ColorField {...props} />;
    case "agent-ref":
      return <AgentRefField {...props} />;
    case "multiselect":
      return enumOf(props.prop.items ?? {}) ? <EnumChips {...props} /> : <TagList {...props} />;
    case "symbol-list":
      return <SymbolList {...props} />;
    default:
      return <TextField {...props} />;
  }
}

const unitSuffix = (prop: JsonSchema) =>
  prop["x-orion-unit"] ? <span className="text-xs text-muted-foreground">{prop["x-orion-unit"]}</span> : null;

function TextField({
  id, prop, value, onChange, disabled, invalid, multiline, rows, mono, type, placeholder,
}: Props & { multiline?: boolean; rows?: number; mono?: boolean; type?: string; placeholder?: string }) {
  const text = value == null ? "" : String(value);
  const set = (v: string) => onChange(v === "" && isNullable(prop) ? null : v);
  if (multiline) {
    return (
      <Textarea
        id={id}
        rows={rows}
        value={text}
        disabled={disabled}
        aria-invalid={invalid}
        className={cn(mono && "font-mono text-xs")}
        onChange={(e) => set(e.target.value)}
      />
    );
  }
  return (
    <Input
      id={id}
      type={type ?? "text"}
      value={text}
      placeholder={placeholder}
      disabled={disabled}
      aria-invalid={invalid}
      className={cn(mono && "font-mono")}
      onChange={(e) => set(e.target.value)}
    />
  );
}

function NumberField({ id, name, prop, value, onChange, disabled, invalid }: Props) {
  const step = prop["x-orion-step"] ?? (baseType(prop) === "integer" ? 1 : "any");
  return (
    <div className="flex items-center gap-2">
      <Input
        id={id}
        type="number"
        className={cn("w-40 font-mono", isMoneyKey(name) && "private")}
        value={value == null ? "" : String(value)}
        min={prop.minimum}
        max={prop.maximum}
        step={step}
        disabled={disabled}
        aria-invalid={invalid}
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
      />
      {unitSuffix(prop)}
      {prop.minimum !== undefined && prop.maximum !== undefined && (
        <span className="font-mono text-xs text-muted-foreground">
          {prop.minimum}–{prop.maximum}
        </span>
      )}
    </div>
  );
}

function SliderField({ id, name, prop, value, onChange, disabled }: Props) {
  const min = prop.minimum ?? 0;
  const max = prop.maximum ?? 100;
  const step = prop["x-orion-step"] ?? (baseType(prop) === "integer" ? 1 : (max - min) / 100);
  const n = typeof value === "number" ? value : min;
  return (
    <div className="flex items-center gap-3">
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={n}
        disabled={disabled}
        className="h-1.5 w-full max-w-md cursor-pointer accent-[var(--orion-accent)]"
        onChange={(e) => onChange(Number(e.target.value))}
      />
      <Input
        type="number"
        aria-label={`${prop["x-orion-label"]} value`}
        className={cn("w-24 font-mono", isMoneyKey(name) && "private")}
        min={min}
        max={max}
        step={step}
        value={n}
        disabled={disabled}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      {unitSuffix(prop)}
    </div>
  );
}

function SelectField({ id, prop, value, onChange, disabled }: Props) {
  const options = enumOf(prop) ?? [];
  return (
    <NativeSelect
      id={id}
      value={value == null ? "" : String(value)}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value === "" && isNullable(prop) ? null : e.target.value)}
    >
      {isNullable(prop) && <option value="">—</option>}
      {options.map((o) => (
        <option key={String(o)} value={String(o)}>
          {String(o).replaceAll("_", " ")}
        </option>
      ))}
    </NativeSelect>
  );
}

function ColorField({ id, value, onChange, disabled }: Props) {
  const v = typeof value === "string" ? value : "#34d399";
  return (
    <div className="flex items-center gap-2">
      <input
        id={id}
        type="color"
        value={v}
        disabled={disabled}
        className="h-8 w-12 cursor-pointer rounded border border-border bg-transparent"
        onChange={(e) => onChange(e.target.value)}
      />
      <span className="font-mono text-xs text-muted-foreground">{v}</span>
    </div>
  );
}

function AgentRefField({ id, prop, value, onChange, disabled }: Props) {
  const agents = useConfigList<{ name: string; title: string }>("agent");
  return (
    <NativeSelect
      id={id}
      value={value == null ? "" : String(value)}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value === "" && isNullable(prop) ? null : e.target.value)}
    >
      <option value="">— none —</option>
      {agents.data?.map((a) => (
        <option key={a.key} value={a.key}>
          {a.data.name} ({a.key})
        </option>
      ))}
    </NativeSelect>
  );
}

function Chip({ children, onRemove, disabled }: { children: React.ReactNode; onRemove?: () => void; disabled?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-md border border-border bg-muted px-2 py-0.5 font-mono text-xs">
      {children}
      {onRemove && !disabled && (
        <button type="button" onClick={onRemove} aria-label="Remove" className="text-muted-foreground hover:text-foreground">
          <X className="size-3" />
        </button>
      )}
    </span>
  );
}

function EnumChips({ prop, value, onChange, disabled }: Props) {
  const options = enumOf(prop.items ?? {}) ?? [];
  const selected = new Set(Array.isArray(value) ? value.map(String) : []);
  return (
    <div className="flex flex-wrap gap-2">
      {options.map((o) => {
        const on = selected.has(String(o));
        return (
          <button
            key={String(o)}
            type="button"
            disabled={disabled}
            aria-pressed={on}
            onClick={() => {
              const next = new Set(selected);
              if (on) next.delete(String(o));
              else next.add(String(o));
              onChange(options.map(String).filter((x) => next.has(x)));
            }}
            className={cn(
              "rounded-md border px-2.5 py-1 text-xs transition-colors",
              on ? "border-orion-accent bg-orion-accent/15 text-foreground" : "border-border text-muted-foreground hover:text-foreground",
            )}
          >
            {String(o).replaceAll("_", " ")}
          </button>
        );
      })}
    </div>
  );
}

function TagList({ value, onChange, disabled }: Props) {
  const items = Array.isArray(value) ? value.map(String) : [];
  const [draft, setDraft] = useState("");
  const add = () => {
    const v = draft.trim();
    if (v && !items.includes(v)) onChange([...items, v]);
    setDraft("");
  };
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-1.5">
        {items.map((it, i) => (
          <Chip key={it} disabled={disabled} onRemove={() => onChange(items.filter((_, j) => j !== i))}>
            {it}
          </Chip>
        ))}
        {items.length === 0 && <span className="text-xs text-muted-foreground">None</span>}
      </div>
      {!disabled && (
        <div className="flex max-w-sm gap-2">
          <Input
            value={draft}
            placeholder="Add…"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                add();
              }
            }}
          />
          <button type="button" onClick={add} className="rounded-md border border-border px-2" aria-label="Add">
            <Plus className="size-4" />
          </button>
        </div>
      )}
    </div>
  );
}

function SymbolList({ value, onChange, disabled }: Props) {
  const items = Array.isArray(value) ? value.map(String) : [];
  const [q, setQ] = useState("");
  const [results, setResults] = useState<{ symbol: string; exchange: string; name: string | null }[]>([]);
  const [error, setError] = useState<string | null>(null);

  const add = (sym: string) => {
    const s = sym.trim().toUpperCase();
    if (s && !items.includes(s)) onChange([...items, s]);
    setQ("");
    setResults([]);
  };

  const search = async (text: string) => {
    setQ(text);
    setError(null);
    if (text.trim().length < 2) return setResults([]);
    try {
      setResults(await searchSymbols(text.trim(), "NSE"));
    } catch {
      setError("Symbol search unavailable (OpenAlgo). Press Enter to add the symbol as typed.");
      setResults([]);
    }
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-1.5">
        {items.map((s, i) => (
          <Chip key={s} disabled={disabled} onRemove={() => onChange(items.filter((_, j) => j !== i))}>
            {s}
          </Chip>
        ))}
        <span className="self-center font-mono text-xs text-muted-foreground">{items.length} symbols</span>
      </div>
      {!disabled && (
        <div className="relative max-w-sm">
          <Input
            value={q}
            placeholder="Search symbol…"
            onChange={(e) => void search(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                add(results[0]?.symbol ?? q);
              }
            }}
          />
          {results.length > 0 && (
            <div className="absolute z-20 mt-1 max-h-64 w-full overflow-auto rounded-md border border-border bg-popover p-1 shadow-md">
              {results.map((r) => (
                <button
                  key={`${r.exchange}:${r.symbol}`}
                  type="button"
                  className="flex w-full items-center justify-between rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
                  onClick={() => add(r.symbol)}
                >
                  <span className="font-mono">{r.symbol}</span>
                  <span className="truncate pl-3 text-xs text-muted-foreground">{r.name}</span>
                </button>
              ))}
            </div>
          )}
          {error && <p className="mt-1 text-xs text-muted-foreground">{error}</p>}
        </div>
      )}
    </div>
  );
}
