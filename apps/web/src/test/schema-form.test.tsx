import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { ConfigKind } from "@/api/client";
import { SchemaForm } from "@/components/schema-form/SchemaForm";
import { TooltipProvider } from "@/components/ui/tooltip";

import kindsJson from "./kinds.fixture.json";

const kinds = kindsJson as unknown as ConfigKind[];

// Snapshot of GET /api/config/kinds. Refresh after changing orion/config/schema.py:
//   curl -s http://127.0.0.1:8100/api/config/kinds > src/test/kinds.fixture.json

vi.stubGlobal("fetch", vi.fn(async () => new Response("[]", { status: 200 })));

function defaults(schema: ConfigKind["schema"]): Record<string, unknown> {
  return Object.fromEntries(Object.entries(schema.properties ?? {}).map(([k, p]) => [k, p.default ?? null]));
}

describe("SchemaForm renders every config kind with no per-kind code", () => {
  for (const kind of kinds) {
    it(kind.kind, () => {
      const { container } = render(
        <QueryClientProvider client={new QueryClient()}>
          <TooltipProvider>
            <SchemaForm schema={kind.schema} value={defaults(kind.schema)} onChange={() => {}} />
          </TooltipProvider>
        </QueryClientProvider>,
      );
      for (const name of Object.keys(kind.schema.properties ?? {})) {
        expect(container.querySelector(`[data-field="${name}"]`), `${kind.kind}.${name}`).not.toBeNull();
      }
    });
  }

  it("shows a field-level error", () => {
    const risk = kinds.find((k) => k.kind === "risk")!;
    const { getByText } = render(
      <QueryClientProvider client={new QueryClient()}>
        <TooltipProvider>
          <SchemaForm
            schema={risk.schema}
            value={defaults(risk.schema)}
            onChange={() => {}}
            errors={[{ loc: ["risk_per_trade_pct"], msg: "Input should be less than or equal to 2", type: "x" }]}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    );
    expect(getByText("Input should be less than or equal to 2")).toBeTruthy();
  });
});
