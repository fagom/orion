import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

import { QuietOverview } from "@/components/today/QuietOverview";
import { setAmountsHidden } from "@/lib/privacy";

let capital: number | null = 1_000_000;
vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(
  url.endsWith("/account") ? { snapshot: { paper_day_pnl: -4600 }, paper_capital_inr: capital, paper_loss_limit_inr: 20000, halted: false }
    : url.includes("/live") ? { events: [], journeys: [] } : url.includes("/firm/status") ? { day_pnl: -4600 } : [],
), { status: 200 })));

afterEach(() => {
  cleanup();
  setAmountsHidden(false);
  capital = 1_000_000;
});

async function peek() {
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}><MemoryRouter><QuietOverview /></MemoryRouter></QueryClientProvider>,
  );
  await act(() => new Promise((r) => setTimeout(r, 50)));
  fireEvent.click(screen.getByText("Peek"));
  return container.querySelector("h2")!;
}

it("peeks at the amount when amounts are shown", async () => {
  expect((await peek()).textContent).toBe("−₹4,600 today");
});

it("peeks at a percentage when amounts are hidden, and follows the eye button while open", async () => {
  setAmountsHidden(true);
  const h = await peek();
  expect(h.textContent).toBe("−0.46% today");
  act(() => setAmountsHidden(false));
  expect(h.textContent).toBe("−₹4,600 today");
  act(() => setAmountsHidden(true));
  expect(h.textContent).not.toContain("4,600");
});

it("blurs the amount when there is no capital to compare with", async () => {
  capital = null;
  setAmountsHidden(true);
  expect((await peek()).querySelector(".private")?.textContent).toBe("−₹4,600");
});
