"""The risk gate: the last check before any paper order, and the only one that
cannot be overruled. Agents may veto or shrink a trade; they can never get a
trade past this gate or make it larger than the gate allows.

Pure function: everything it needs (config, the proposed trade, the desk's
book, the desk's session, the time) is passed in, so it behaves identically
live and in replay. Quantities are shares for equity and lots for futures;
`multiplier` converts a 1-point price move into rupees per unit.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Literal

from orion.config.schema import FirmConfig, RiskConfig
from orion.config.snapshot import Session
from orion.data.sectors import sector_of


@dataclass(frozen=True)
class OpenPosition:
    symbol: str
    side: str
    qty: int
    entry_price: float
    last_price: float
    multiplier: float = 1.0
    group: str = ""

    @property
    def notional(self) -> float:
        return self.qty * self.entry_price * self.multiplier

    @property
    def unrealized(self) -> float:
        sign = 1 if self.side == "BUY" else -1
        return sign * (self.last_price - self.entry_price) * self.qty * self.multiplier


@dataclass(frozen=True)
class BookState:
    capital: float
    open_positions: list[OpenPosition]
    realized_pnl_today: float
    trades_today: int
    last_entry_at: datetime | None
    losses_today: int = 0  # this desk's trades closed at a loss today (partials merged into their trade)

    @property
    def day_pnl(self) -> float:
        return self.realized_pnl_today + sum(p.unrealized for p in self.open_positions)


@dataclass(frozen=True)
class ProposedTrade:
    symbol: str
    side: str
    qty: int
    entry: float
    stop: float
    multiplier: float = 1.0
    instrument: str = "equity"
    group: str = ""


@dataclass(frozen=True)
class GateResult:
    action: Literal["allow", "reduce", "block"]
    qty: int
    reasons: list[str] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"action": self.action, "qty": self.qty, "reasons": self.reasons, "checks": self.checks}


def _hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def evaluate(
    trade: ProposedTrade, book: BookState, risk: RiskConfig, firm: FirmConfig, session: Session, now: datetime,
    halt_reason: str | None = None, one_lot_max_risk_pct: float = 0.0,
) -> GateResult:
    """`one_lot_max_risk_pct` (the desk's one-lot allowance): when risk per trade rounds a futures or options
    trade to zero lots, allow one lot if its loss at the stop stays within this % of the book."""
    checks: dict[str, bool] = {}
    reasons: list[str] = []
    futures = trade.instrument == "futures"
    options = trade.instrument == "options"
    unit = "lots" if (futures or options) else "shares"

    def block(check: str, reason: str) -> GateResult:
        checks[check] = False
        return GateResult("block", 0, [*reasons, reason], checks)

    # ---- hard blocks -------------------------------------------------------
    if not firm.trading_enabled:
        return block("kill_switch", "Firm kill switch is on (trading disabled)")
    checks["kill_switch"] = True

    if halt_reason:
        return block("day_halt", f"Trading halted for today by the account guard: {halt_reason}")
    checks["day_halt"] = True

    open_t = datetime.combine(now.date(), _hhmm(session.open), now.tzinfo)
    earliest = open_t + timedelta(minutes=risk.no_trade_after_open_min)
    latest = datetime.combine(now.date(), _hhmm(session.last_entry), now.tzinfo)
    if now < earliest:
        return block("time_window", f"Before first allowed entry ({earliest:%H:%M})")
    if now > latest:
        return block("time_window", f"After last allowed entry ({latest:%H:%M})")
    checks["time_window"] = True

    loss_limit = book.capital * risk.daily_loss_limit_pct / 100
    if book.day_pnl <= -loss_limit:
        return block("daily_loss", f"Day P&L {book.day_pnl:,.0f} has hit the daily loss limit (-{loss_limit:,.0f})")
    checks["daily_loss"] = True

    if book.losses_today >= risk.max_losses_per_desk_day:
        return block("desk_losses", f"{book.losses_today} losing trades today (max {risk.max_losses_per_desk_day}); "
                                    "no new entries until tomorrow")
    checks["desk_losses"] = True

    if book.trades_today >= risk.max_trades_per_day:
        return block("max_trades", f"Already {book.trades_today} trades today (max {risk.max_trades_per_day})")
    checks["max_trades"] = True

    if len(book.open_positions) >= risk.max_open_positions:
        return block("max_positions", f"{len(book.open_positions)} positions open (max {risk.max_open_positions})")
    checks["max_positions"] = True

    if book.last_entry_at and now - book.last_entry_at < timedelta(minutes=risk.min_minutes_between_trades):
        last_local = book.last_entry_at.astimezone(now.tzinfo) if now.tzinfo else book.last_entry_at
        return block("cooldown", f"Last entry at {last_local:%H:%M}; cooldown is "
                                 f"{risk.min_minutes_between_trades} min")
    checks["cooldown"] = True

    if any(p.symbol == trade.symbol for p in book.open_positions):
        return block("duplicate", f"Already holding {trade.symbol}")
    checks["duplicate"] = True

    group = trade.group or sector_of(trade.symbol)
    in_group = [p.symbol for p in book.open_positions if (p.group or sector_of(p.symbol)) == group]
    if len(in_group) >= risk.max_positions_per_group:
        return block("group_position", f"Already holding {', '.join(in_group)} in group '{group}' "
                                       f"(max {risk.max_positions_per_group} open per group)")
    checks["group_position"] = True

    # ---- size caps (reduce, never increase) -------------------------------
    qty = trade.qty
    per_unit = abs(trade.entry - trade.stop) * trade.multiplier  # rupees lost per share/lot at the stop
    unit_notional = trade.entry * trade.multiplier
    if per_unit <= 0 or unit_notional <= 0:
        return block("valid_prices", "Entry and stop must differ and be positive")

    def cap(check: str, limit: int, reason: str) -> None:
        nonlocal qty
        if qty > limit:
            reasons.append(reason.format(limit=limit, unit=unit))
            qty = limit
        checks[check] = True

    by_risk = math.floor(book.capital * risk.risk_per_trade_pct / 100 / per_unit)
    if by_risk < 1 and (futures or options) and 0 < per_unit <= book.capital * one_lot_max_risk_pct / 100:
        reasons.append(f"One lot risks ₹{per_unit:,.0f}, over the {risk.risk_per_trade_pct:g}% risk budget but "
                       f"within the desk's {one_lot_max_risk_pct:g}% one-lot allowance")
        by_risk = 1
    cap("risk_per_trade", by_risk, "Risk per trade caps size at {limit} {unit}")
    if options:
        cap("max_lots", risk.options_max_lots, "Max {limit} lots per position")
        cap("notional", math.floor(book.capital * risk.options_max_premium_pct / 100 / unit_notional),
            "Premium cap allows {limit} {unit}")
        group_pct = risk.options_max_group_premium_pct
    elif futures:
        cap("max_lots", risk.futures_max_lots, "Max {limit} lots per position")
        cap("notional", math.floor(book.capital * risk.futures_max_notional_pct / 100 / unit_notional),
            "Futures notional cap allows {limit} {unit}")
        group_pct = risk.futures_max_group_notional_pct
    else:
        cap("notional", math.floor(book.capital * risk.max_symbol_exposure_pct / 100 / unit_notional),
            "Symbol notional cap allows {limit} {unit}")
        group_pct = risk.max_sector_exposure_pct

    used = sum(p.notional for p in book.open_positions if (p.group or sector_of(p.symbol)) == group)
    room = book.capital * group_pct / 100 - used
    cap("sector_exposure", max(0, math.floor(room / unit_notional)), f"Group '{group}' cap allows {{limit}} {{unit}}")

    if qty < 1:
        return block("min_size", f"Size rounds to zero {unit} after caps")
    return GateResult("reduce" if qty < trade.qty else "allow", qty, reasons, checks)
