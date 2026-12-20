"""The index trend rule on daily closes, exactly as research/bhav/swing.py tested it (LOG #27).

    enter   the 10-day EMA crosses above the 50-day EMA at today's close
    exit    the 10-day EMA falls back below the 50-day, or the close falls 3 ATR below the best close since entry
            (ATR here = the mean absolute daily % change of the last 14 closes)

Signals come from the close; the desk acts on them the next session, near its close.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from itertools import pairwise
from typing import Any

WARMUP = 60   # closes needed before a cross counts (the backtest started looking at the 60th session)


def ema(xs: Sequence[float], span: int) -> list[float]:
    """Exponential average with pandas' `ewm(span=..., adjust=True)` weighting."""
    w = 1 - 2 / (span + 1)
    out, num, den = [], 0.0, 0.0
    for x in xs:
        num = x + w * num
        den = 1 + w * den
        out.append(num / den)
    return out


def atr_pct(xs: Sequence[float], n: int) -> float:
    """Mean absolute daily % change of the last n closes."""
    if len(xs) < n + 1:
        return float("nan")
    tail = xs[-(n + 1):]
    return sum(abs(b / a - 1) for a, b in pairwise(tail)) / n


@dataclass
class TrendState:
    symbol: str
    day: date
    close: float
    ema_fast: float
    ema_slow: float
    atr_pct: float
    up: bool
    crossed_up: bool           # the trend turned up at this close: an entry signal when flat
    in_trade_since: date | None = None
    best: float | None = None  # best close since the trade's signal day
    trail: float | None = None # exit if a close falls below this
    exit: bool = False
    exit_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["day"] = self.day.isoformat()
        d["in_trade_since"] = self.in_trade_since.isoformat() if self.in_trade_since else None
        return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in d.items()}


def evaluate(symbol: str, days: Sequence[date], closes: Sequence[float], *, fast: int, slow: int, atr_sessions: int,
             trail_atr: float, in_trade_since: date | None = None) -> TrendState:
    """The rule at the last close. `in_trade_since` is the signal day of an open trade, if there is one."""
    if len(closes) < WARMUP + 1 or len(days) != len(closes):
        raise ValueError(f"{symbol}: {len(closes)} closes, need at least {WARMUP + 1}")
    f, s = ema(closes, fast), ema(closes, slow)
    up_now, up_prev = f[-1] > s[-1], f[-2] > s[-2]
    st = TrendState(symbol, days[-1], float(closes[-1]), f[-1], s[-1], atr_pct(closes, atr_sessions), up_now,
                    up_now and not up_prev)
    if in_trade_since is not None:
        since = [c for d, c in zip(days, closes) if d >= in_trade_since]
        st.in_trade_since = in_trade_since
        st.best = max(since) if since else st.close
        st.trail = st.best * (1 - trail_atr * st.atr_pct)
        if days[-1] > in_trade_since:  # no exit on the signal day itself
            if st.close < st.trail:
                st.exit, st.exit_reason = True, f"close {st.close:,.2f} below the trailing stop {st.trail:,.2f}"
            elif not up_now:
                st.exit, st.exit_reason = True, f"{fast}-day average fell below the {slow}-day"
    return st


def backtest_trades(days: Sequence[date], closes: Sequence[float], *, fast: int, slow: int, atr_sessions: int,
                    trail_atr: float) -> list[tuple[date, date | None]]:
    """(signal day, exit signal day) pairs over a history, walking the same rule day by day."""
    out: list[tuple[date, date | None]] = []
    since: date | None = None
    for i in range(WARMUP, len(closes)):
        st = evaluate("x", days[: i + 1], closes[: i + 1], fast=fast, slow=slow, atr_sessions=atr_sessions,
                      trail_atr=trail_atr, in_trade_since=since)
        if since is None and st.crossed_up:
            since = days[i]
        elif since is not None and st.exit:
            out.append((since, days[i]))
            since = None
    if since is not None:
        out.append((since, None))
    return out
