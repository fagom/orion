import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { PrivateText, rupees } from "../components/trading/Private";
import { isMoneyKey, setAmountsHidden, splitMoney, toggleAmountsHidden } from "../lib/privacy";

const money = (t: string) => splitMoney(t).filter((s) => s.money).map((s) => s.text);

afterEach(() => {
  cleanup();
  setAmountsHidden(false);
});

describe("splitMoney", () => {
  it.each([
    ["Account day P&L ₹-12,345 reached the account loss limit (₹-10,000)", ["₹-12,345", "₹-10,000"]],
    ["1 lot risks ₹2,150 to the stop, above the ₹500 risk budget (0.5% of ₹1,00,000 desk capital)", ["₹2,150", "₹500", "₹1,00,000"]],
    ["daily loss stop: 1,234.50 USDT lost today", ["1,234.50 USDT"]],
    ["Day P&L -4,500 is past the escalation trigger", ["-4,500"]],
    ["lost ₹1.5L on the day", ["₹1.5L"]],
    ["ADX 21, score 78.5, stop 24,350.00, gained 2.1R and 3.5%", []],
    ["2 lot(s) of NIFTY26JAN24000CE", []],
  ])("%s", (text, expected) => {
    expect(money(text)).toEqual(expected);
    expect(splitMoney(text).map((s) => s.text).join("")).toBe(text);
  });
});

it("knows which config keys hold money", () => {
  expect(["capital_inr", "llm_monthly_budget_usd", "capital_usdt", "chain.cost_per_lot_inr"].every(isMoneyKey)).toBe(true);
  expect(["usdt_inr", "risk_per_trade_pct", "ema_fast"].some(isMoneyKey)).toBe(false);
});

it("marks amounts even while they are being typed out", () => {
  const { container } = render(<PrivateText text="lost 1,234 USDT" upTo={7} />);
  expect(container.textContent).toBe("lost 1,");
  expect(container.querySelector(".private")?.textContent).toBe("1,");
});

it("toggles the page class and remembers it", () => {
  const { container } = render(<>{rupees(125000)}</>);
  expect(container.querySelector(".private")?.textContent).toBe("₹1,25,000");
  toggleAmountsHidden();
  expect(document.documentElement.classList.contains("amounts-hidden")).toBe(true);
  expect(localStorage.getItem("orion.amounts.hidden")).toBe("1");
});
