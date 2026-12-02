"""Market regime from price action: trending up/down, ranging, or transitional.

Ported from the price-action half of OpenAlgo's market_regime_service
(ADX(14) with 25/20 thresholds, EMA 20 vs 50). The options half (net GEX,
max pain) applies to index option chains and is not used for cash equities.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import pandas as pd

from orion.quant.indicators import adx, ema, last

Regime = Literal["trending_up", "trending_down", "ranging", "transitional", "unknown"]

ADX_TRENDING = 25.0
ADX_RANGING = 20.0


@dataclass(frozen=True)
class RegimeRead:
    regime: Regime
    adx: float
    ema_fast: float
    ema_slow: float


def read_regime(bars: pd.DataFrame, fast: int = 20, slow: int = 50, period: int = 14) -> RegimeRead:
    if len(bars) < slow + period:
        return RegimeRead("unknown", math.nan, math.nan, math.nan)
    a = last(adx(bars, period)["adx"])
    f = last(ema(bars, fast))
    s = last(ema(bars, slow))
    if math.isnan(a):
        regime: Regime = "unknown"
    elif a >= ADX_TRENDING:
        regime = "trending_up" if f > s else "trending_down"
    elif a < ADX_RANGING:
        regime = "ranging"
    else:
        regime = "transitional"
    return RegimeRead(regime, a, f, s)


def regime_fit(regime: Regime, side: str) -> float:
    """0-100: how well a trend-following entry on `side` fits the regime."""
    if regime == "unknown":
        return 50.0
    if regime == "transitional":
        return 60.0
    if regime == "ranging":
        return 30.0
    aligned = (regime == "trending_up") == (side == "BUY")
    return 100.0 if aligned else 0.0


def htf_alignment(htf_bars: pd.DataFrame, side: str, fast: int = 20, slow: int = 50) -> float:
    """0-100: does the higher timeframe agree with the trade direction?"""
    if len(htf_bars) < fast:
        return 50.0
    close = float(htf_bars["close"].iloc[-1])
    f = last(ema(htf_bars, fast))
    s = last(ema(htf_bars, slow)) if len(htf_bars) >= slow else math.nan
    up = close > f and (math.isnan(s) or f > s)
    down = close < f and (math.isnan(s) or f < s)
    if (up and side == "BUY") or (down and side == "SELL"):
        return 100.0
    if (up and side == "SELL") or (down and side == "BUY"):
        return 0.0
    return 50.0


def reversion_fit(regime: Regime, side: str) -> float:
    """0-100: how well a fade (mean-reversion entry) on `side` fits the regime. Best in ranges; worst
    when fading a strong trend."""
    if regime == "ranging":
        return 100.0
    if regime in ("unknown", "transitional"):
        return 70.0
    against = (regime == "trending_up") == (side == "SELL")
    return 20.0 if against else 60.0
