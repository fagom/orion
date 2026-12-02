"""Indicators on bars, computed locally with OpenAlgo's `openalgo.ta` library.

The same library OpenAlgo's own MCP `calculate_indicator` tool uses, so values
match what the OpenAlgo instance would report for the same candles.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from openalgo import ta


def _series(values, index: pd.Index) -> pd.Series:
    if isinstance(values, pd.Series):
        return values.set_axis(index)
    return pd.Series(np.asarray(values, dtype=float), index=index)


def ema(bars: pd.DataFrame, period: int) -> pd.Series:
    return _series(ta.ema(bars["close"], period), bars.index)


def atr(bars: pd.DataFrame, period: int = 14) -> pd.Series:
    return _series(ta.atr(bars["high"], bars["low"], bars["close"], period), bars.index)


def adx(bars: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Returns +DI, -DI and ADX as columns."""
    plus_di, minus_di, adx_ = ta.adx(bars["high"], bars["low"], bars["close"], period)
    return pd.DataFrame(
        {"plus_di": _series(plus_di, bars.index), "minus_di": _series(minus_di, bars.index),
         "adx": _series(adx_, bars.index)}
    )


def rsi(bars: pd.DataFrame, period: int = 14) -> pd.Series:
    return _series(ta.rsi(bars["close"], period), bars.index)


def last(series: pd.Series) -> float:
    """Last finite value, NaN if none."""
    clean = series.dropna()
    return float(clean.iloc[-1]) if not clean.empty else float("nan")
