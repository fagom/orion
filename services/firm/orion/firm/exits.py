"""Exit management for an open position, as a pure function of the position, the prices seen since
the last check, and the desk's exit settings. Used by live monitoring and by replays alike.

Order inside one check (conservative when several things happen in the same interval):
  1. the stop as it stood (initial, breakeven or trailed) → exit
  2. the target → exit
  3. update the best price; book a partial at its level; move the stop (breakeven / trail)
  4. time stop (not enough progress after N bars) → exit at the last price
  5. session square-off → exit at the last price

All levels are in the position's own prices (the option premium for options), and 1R is the
distance from entry to the stop the trade was opened with.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from orion.config.schema import DeskConfig
from orion.firm.ledger import PositionRow


@dataclass(frozen=True)
class ExitAction:
    close: tuple[float, str] | None      # (price before slippage, reason)
    partial: tuple[int, float] | None    # (qty, price before slippage)
    stop: float
    best: float
    partial_done: bool


def r_multiple(p: PositionRow, price: float) -> float:
    init = p.initial_stop if p.initial_stop is not None else p.stop
    risk = abs(p.entry_price - init)
    if risk <= 0:
        return 0.0
    return (price - p.entry_price) / risk if p.side == "BUY" else (p.entry_price - price) / risk


def manage(p: PositionRow, high: float, low: float, last: float, desk: DeskConfig | None, now: datetime,
           square_off: bool, bar: timedelta) -> ExitAction:
    long = p.side == "BUY"
    init = p.initial_stop if p.initial_stop is not None else p.stop
    risk = abs(p.entry_price - init)
    stop = p.stop
    best = p.best_price if p.best_price is not None else p.entry_price

    # 1-2. stop (as it stood), then target
    if (low <= stop) if long else (high >= stop):
        if math.isclose(stop, init):
            reason = "stop"
        elif math.isclose(stop, p.entry_price):
            reason = "breakeven"
        else:
            reason = "trail"
        return ExitAction((stop, reason), None, stop, best, p.partial_done)
    if (high >= p.target) if long else (low <= p.target):
        return ExitAction((p.target, "target"), None, stop, best, p.partial_done)

    # 3. progress: best price, partial, breakeven, trail
    best = max(best, high) if long else min(best, low)
    mfe = r_multiple(p, best)
    partial = None
    partial_done = p.partial_done
    if desk is not None and risk > 0:
        if desk.partial_at_r and not partial_done and mfe >= desk.partial_at_r:
            q = math.floor(p.qty * desk.partial_pct / 100)
            if 1 <= q < p.qty:
                level = p.entry_price + desk.partial_at_r * risk if long else p.entry_price - desk.partial_at_r * risk
                partial = (q, level)
            partial_done = True  # a single lot cannot be split: don't keep trying
        new_stop = stop
        if desk.breakeven_at_r and mfe >= desk.breakeven_at_r:
            new_stop = max(new_stop, p.entry_price) if long else min(new_stop, p.entry_price)
        if desk.trail_start_r and mfe >= desk.trail_start_r:
            trail = best - desk.trail_r * risk if long else best + desk.trail_r * risk
            new_stop = max(new_stop, trail) if long else min(new_stop, trail)
        stop = new_stop

        # 4. time stop
        if desk.time_stop_bars and now - p.opened_at >= desk.time_stop_bars * bar \
                and r_multiple(p, best) < desk.time_stop_min_r:
            return ExitAction((last, "time"), partial, stop, best, partial_done)

    # 5. square-off
    if square_off:
        return ExitAction((last, "square_off"), partial, stop, best, partial_done)
    return ExitAction(None, partial, stop, best, partial_done)
