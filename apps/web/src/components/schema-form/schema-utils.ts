import type { JsonSchema } from "@/api/client";

export function widgetOf(prop: JsonSchema): string {
  if (prop["x-orion-widget"]) return prop["x-orion-widget"];
  const t = baseType(prop);
  if (t === "boolean") return "toggle";
  if (enumOf(prop)) return "select";
  if (t === "integer" || t === "number") return "number";
  if (t === "array") return "multiselect";
  return "text";
}

export function baseType(prop: JsonSchema): string | undefined {
  if (typeof prop.type === "string") return prop.type;
  const nonNull = prop.anyOf?.find((s) => s.type !== "null");
  return nonNull ? baseType(nonNull) : undefined;
}

export function enumOf(prop: JsonSchema): unknown[] | undefined {
  return prop.enum ?? prop.anyOf?.find((s) => s.enum)?.enum;
}

export function isNullable(prop: JsonSchema): boolean {
  return !!prop.anyOf?.some((s) => s.type === "null");
}

export function sameValue(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}
