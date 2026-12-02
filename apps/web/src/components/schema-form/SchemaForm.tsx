/**
 * Renders any Orion config kind from its JSON Schema. Adding a field on the
 * backend makes it appear here with no frontend change. Layout follows
 * Paperclip's agent config form: titled sections, each a bordered panel of
 * labelled rows with help tooltips, toggles on the right.
 */
import { CircleHelp, TrendingUp } from "lucide-react";
import { useMemo } from "react";

import type { FieldError, JsonSchema } from "@/api/client";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { sameValue, widgetOf } from "./schema-utils";
import { FieldInput } from "./widgets";

export type SchemaFormProps = {
  schema: JsonSchema;
  value: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
  errors?: FieldError[];
  /** Values as last saved, to mark changed fields. */
  baseline?: Record<string, unknown>;
  disabled?: boolean;
};

export function SchemaForm({ schema, value, onChange, errors = [], baseline, disabled }: SchemaFormProps) {
  const sections = useMemo(() => groupBySection(schema), [schema]);
  const errorFor = (name: string) => errors.find((e) => e.loc[0] === name)?.msg;
  const formError = errors.find((e) => e.loc.length === 0)?.msg;

  return (
    <div className="flex flex-col gap-8">
      {formError && (
        <div className="rounded-md border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm">{formError}</div>
      )}
      {sections.map(([section, fields]) => (
        <section key={section} className="flex flex-col gap-3">
          <h3 className="text-sm font-medium">{section}</h3>
          <div className="flex flex-col gap-5 rounded-md border border-border p-4">
            {fields.map(([name, prop]) => (
              <FieldRow
                key={name}
                name={name}
                prop={prop}
                value={value[name]}
                changed={baseline !== undefined && !sameValue(baseline[name], value[name])}
                error={errorFor(name)}
                disabled={disabled}
                onChange={(v) => onChange({ ...value, [name]: v })}
              />
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}

function FieldRow(props: {
  name: string;
  prop: JsonSchema;
  value: unknown;
  changed: boolean;
  error?: string;
  disabled?: boolean;
  onChange: (v: unknown) => void;
}) {
  const { name, prop, value, changed, error, disabled, onChange } = props;
  const label = prop["x-orion-label"] ?? prop.title ?? name;
  const help = prop["x-orion-help"];
  const risk = prop["x-orion-risk"];
  const inline = widgetOf(prop) === "toggle";
  const id = `field-${name}`;

  const header = (
    <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
      <label htmlFor={id} className={cn(changed && "text-foreground")}>
        {label}
        {changed && <span className="ml-1 text-orion-accent">•</span>}
      </label>
      {help && (
        <Tooltip>
          <TooltipTrigger asChild>
            <CircleHelp className="size-3.5 cursor-help" aria-label={`About ${label}`} />
          </TooltipTrigger>
          <TooltipContent className="max-w-xs">{help}</TooltipContent>
        </Tooltip>
      )}
      {risk && (
        <Tooltip>
          <TooltipTrigger asChild>
            <TrendingUp className="size-3.5 text-[var(--status-trade-reduced)]" aria-label="Risk parameter" />
          </TooltipTrigger>
          <TooltipContent className="max-w-xs">
            {risk === "enable" ? "Turning this on" : risk === "increase" ? "Raising this" : "Lowering this"} raises
            risk. Agents cannot make that change without your approval.
          </TooltipContent>
        </Tooltip>
      )}
    </div>
  );

  return (
    <div className={cn("flex gap-2", inline ? "items-center justify-between" : "flex-col")} data-field={name}>
      {header}
      <FieldInput id={id} name={name} prop={prop} value={value} onChange={onChange} disabled={disabled} invalid={!!error} />
      {error && <p className="text-xs text-destructive">{error}</p>}
    </div>
  );
}

function groupBySection(schema: JsonSchema): [string, [string, JsonSchema][]][] {
  const out = new Map<string, [string, JsonSchema][]>();
  for (const [name, prop] of Object.entries(schema.properties ?? {})) {
    const section = prop["x-orion-section"] ?? "General";
    if (!out.has(section)) out.set(section, []);
    out.get(section)!.push([name, prop]);
  }
  return [...out.entries()];
}
