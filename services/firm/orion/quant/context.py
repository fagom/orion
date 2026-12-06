"""Market context: where the index is in its day, and how a stock is doing against it.

Index states (by the last completed bar): "up" beyond the opening-range high, "down" below the
opening-range low, "range" inside it, "unknown" before the range has formed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd


@dataclass(frozen=True)
class IndexState:
    state: str
    day_change_pct: float
    or_high: float | None = None
    or_low: float | None = None


def today(bars: pd.DataFrame) -> pd.DataFrame:
    if bars.empty:
        return bars
    return bars[bars.index.date == bars.index[-1].date()]


def day_change_pct(bars: pd.DataFrame) -> float:
    t = today(bars)
    if t.empty or not t["open"].iloc[0]:
        return 0.0
    return (float(t["close"].iloc[-1]) / float(t["open"].iloc[0]) - 1) * 100


def session_vwap(bars: pd.DataFrame) -> pd.Series:
    """VWAP of today's bars (typical price weighted by volume). Empty when there is no volume."""
    t = today(bars)
    if t.empty or float(t["volume"].sum()) <= 0:
        return pd.Series(dtype=float)
    tp = (t["high"] + t["low"] + t["close"]) / 3
    return (tp * t["volume"]).cumsum() / t["volume"].cumsum().replace(0, float("nan"))


def index_state(bars: pd.DataFrame, session_open: str, or_minutes: int) -> IndexState:
    t = today(bars)
    if t.empty:
        return IndexState("unknown", 0.0)
    h, m = (int(x) for x in session_open.split(":"))
    first = t.index[0]
    start = first.replace(hour=h, minute=m, second=0, microsecond=0)
    or_end = start + timedelta(minutes=or_minutes)
    step = (t.index[1] - t.index[0]) if len(t) > 1 else timedelta(minutes=5)
    rng = t[t.index + step <= or_end]          # bars that closed inside the opening range
    after = t[t.index + step > or_end]
    chg = day_change_pct(bars)
    if rng.empty or after.empty:
        return IndexState("unknown", chg)
    hi, lo = float(rng["high"].max()), float(rng["low"].min())
    c = float(t["close"].iloc[-1])
    state = "up" if c > hi else "down" if c < lo else "range"
    return IndexState(state, chg, hi, lo)


def trend_allowed(state: IndexState, side: str) -> bool:
    return (state.state == "up" and side == "BUY") or (state.state == "down" and side == "SELL")


def rs_allowed(stock_change_pct: float, index_change_pct: float, side: str) -> bool:
    return stock_change_pct > index_change_pct if side == "BUY" else stock_change_pct < index_change_pct


def prior_close(bars: pd.DataFrame) -> float | None:
    """Close of the last bar before today's session, or None without a previous session."""
    if bars.empty:
        return None
    before = bars[bars.index.date < bars.index[-1].date()]
    return float(before["close"].iloc[-1]) if not before.empty else None


def day_trend_allowed(bars: pd.DataFrame, side: str) -> bool:
    """Buy only above the previous session's close, short only below it (False without one)."""
    pc = prior_close(bars)
    if pc is None:
        return False
    c = float(bars["close"].iloc[-1])
    return c > pc if side == "BUY" else c < pc


def vol_percentile(bars: pd.DataFrame, period: int = 14) -> float | None:
    """Where the latest ATR% (ATR / close) ranks among the loaded bars, 0-100. None with too little history."""
    from orion.quant.indicators import atr

    if len(bars) < period * 5:
        return None
    pct = (atr(bars, period) / bars["close"]).dropna()
    if len(pct) < period * 4:
        return None
    return float((pct < pct.iloc[-1]).mean() * 100)


__all__ = ["IndexState", "day_change_pct", "day_trend_allowed", "index_state", "prior_close", "rs_allowed",
           "session_vwap", "today", "trend_allowed", "vol_percentile", "datetime"]
