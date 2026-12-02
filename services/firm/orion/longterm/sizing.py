"""Turn target weights into orders, deterministically, within the book's limits.

The portfolio manager (agent or the equal-weight fallback) proposes target
weights; this module enforces the limits whatever was proposed:

* each position ≤ max_position_pct, at most max_holdings positions;
* each sector ≤ max_sector_pct (largest targets keep their room first);
* at least min_cash_pct stays in cash; buys are scaled down to the cash
  available after sells;
* trades smaller than min_trade_inr are skipped; quantities are whole shares.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from orion.config.schema import LongTermConfig
from orion.data.sectors import sector_of


@dataclass(frozen=True)
class Holding:
    symbol: str
    qty: int
    avg_cost: float
    price: float

    @property
    def value(self) -> float:
        return self.qty * self.price


@dataclass(frozen=True)
class Target:
    symbol: str
    weight_pct: float  # of the book
    action: str        # buy | add | hold | trim | exit
    reason: str


@dataclass(frozen=True)
class Order:
    symbol: str
    side: str
    qty: int
    price: float
    target_weight_pct: float
    action: str
    reason: str

    @property
    def notional(self) -> float:
        return round(self.qty * self.price, 2)


def clamp_targets(cfg: LongTermConfig, targets: list[Target]) -> tuple[list[Target], list[str]]:
    """Apply position, count, sector and cash limits to proposed weights."""
    notes: list[str] = []
    out: list[Target] = []
    budget = 100.0 - cfg.min_cash_pct
    sector_used: dict[str, float] = {}
    kept = 0
    for t in sorted(targets, key=lambda t: t.weight_pct, reverse=True):
        w = max(0.0, t.weight_pct)
        if w > 0 and kept >= cfg.max_holdings:
            notes.append(f"{t.symbol}: over the {cfg.max_holdings}-holding limit, set to 0%")
            w = 0.0
        if w > cfg.max_position_pct:
            notes.append(f"{t.symbol}: {w:.1f}% capped at {cfg.max_position_pct:.1f}%")
            w = cfg.max_position_pct
        sector = sector_of(t.symbol)
        room = cfg.max_sector_pct - sector_used.get(sector, 0.0)
        if w > room:
            notes.append(f"{t.symbol}: sector '{sector}' room {max(room, 0):.1f}%")
            w = max(0.0, room)
        if w > budget:
            notes.append(f"{t.symbol}: cash reserve leaves {max(budget, 0):.1f}%")
            w = max(0.0, budget)
        budget -= w
        sector_used[sector] = sector_used.get(sector, 0.0) + w
        if w > 0:
            kept += 1
        out.append(Target(t.symbol, round(w, 3), t.action if w > 0 or t.action == "exit" else "exit", t.reason))
    return out, notes


def orders_for(cfg: LongTermConfig, holdings: dict[str, Holding], cash: float, prices: dict[str, float],
               targets: list[Target]) -> tuple[list[Order], list[str]]:
    book = cash + sum(h.value for h in holdings.values())
    targets, notes = clamp_targets(cfg, targets)
    wanted = {t.symbol: t for t in targets}
    # Anything held but not in the targets is an exit.
    for sym in holdings:
        if sym not in wanted:
            wanted[sym] = Target(sym, 0.0, "exit", "not in the target portfolio")

    sells: list[Order] = []
    buys: list[tuple[Target, float, float]] = []
    for sym, t in wanted.items():
        price = prices.get(sym) or (holdings[sym].price if sym in holdings else None)
        if not price or price <= 0:
            notes.append(f"{sym}: no price, skipped")
            continue
        current = holdings[sym].value if sym in holdings else 0.0
        delta = book * t.weight_pct / 100 - current
        if abs(delta) < cfg.min_trade_inr and not (t.weight_pct == 0 and sym in holdings):
            continue
        if delta < 0:
            qty = holdings[sym].qty if t.weight_pct == 0 else min(holdings[sym].qty, math.floor(-delta / price))
            if qty > 0:
                sells.append(Order(sym, "SELL", qty, price, t.weight_pct, "exit" if t.weight_pct == 0 else "trim",
                                   t.reason))
        else:
            buys.append((t, price, delta))

    available = cash + sum(o.notional for o in sells) - book * cfg.min_cash_pct / 100
    wanted_cash = sum(d for _, _, d in buys)
    scale = min(1.0, available / wanted_cash) if wanted_cash > 0 else 0.0
    if 0 < scale < 1:
        notes.append(f"buys scaled to {scale:.0%} of target to keep the cash reserve")
    out = list(sells)
    for t, price, delta in buys:
        qty = math.floor(delta * scale / price)
        if qty > 0 and qty * price >= cfg.min_trade_inr:
            out.append(Order(t.symbol, "BUY", qty, price, t.weight_pct,
                             "add" if t.symbol in holdings else "buy", t.reason))
    return out, notes


def equal_weight_targets(cfg: LongTermConfig, ranked_eligible: list[str], holdings: dict[str, Holding],
                         failing: set[str]) -> list[Target]:
    """The no-agent fallback: hold the top-ranked eligible stocks in equal weight; exit failing holdings."""
    n = min(cfg.max_holdings, len(ranked_eligible))
    weight = min(cfg.max_position_pct, (100 - cfg.min_cash_pct) / n) if n else 0
    targets = [Target(s, weight, "add" if s in holdings else "buy", f"rank {i} on the screen")
               for i, s in enumerate(ranked_eligible[:n], 1)]
    chosen = {t.symbol for t in targets}
    for sym in holdings:
        if sym not in chosen:
            reason = "fell out of an uptrend" if sym in failing else "dropped out of the top of the screen"
            targets.append(Target(sym, 0.0, "exit", reason))
    return targets
