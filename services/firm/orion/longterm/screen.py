"""The long-term screen: rank a universe on trend, relative strength and risk.

Pure functions of daily bars. A stock is *eligible* only in an established
uptrend (close above its 200-day average, 50-day above 200-day). Eligible stocks
are ranked on a composite of percentile ranks:

    35% 12-month relative strength vs the benchmark
    25% 6-month relative strength
    15% low volatility (annualised)
    15% shallow 1-year drawdown
    10% closeness to the 52-week high
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from orion.data.sectors import sector_of

WEIGHTS = {"rs_12m": 0.35, "rs_6m": 0.25, "low_vol": 0.15, "shallow_dd": 0.15, "near_high": 0.10}
TRADING_DAYS = {"6m": 126, "12m": 252}


@dataclass
class ScreenRow:
    symbol: str
    eligible: bool
    metrics: dict = field(default_factory=dict)
    score: float | None = None
    rank: int | None = None
    reason: str = ""


def _ret(close: pd.Series, n: int) -> float:
    if len(close) <= n:
        n = len(close) - 1
    if n < 20:
        return math.nan
    return float(close.iloc[-1] / close.iloc[-1 - n] - 1)


def metrics(bars: pd.DataFrame, bench: pd.DataFrame) -> dict:
    close = bars["close"].astype(float)
    b = bench["close"].astype(float)
    if len(close) < 210:
        return {"bars": len(close)}
    sma50, sma200 = close.rolling(50).mean().iloc[-1], close.rolling(200).mean().iloc[-1]
    last = float(close.iloc[-1])
    year = close.iloc[-252:]
    daily = close.pct_change().dropna().iloc[-252:]
    running_max = year.cummax()
    ret_12m, ret_6m = _ret(close, TRADING_DAYS["12m"]), _ret(close, TRADING_DAYS["6m"])
    b12, b6 = _ret(b, TRADING_DAYS["12m"]), _ret(b, TRADING_DAYS["6m"])
    return {
        "bars": len(close),
        "close": round(last, 2),
        "sma50": round(float(sma50), 2),
        "sma200": round(float(sma200), 2),
        "above_200dma": bool(last > sma200),
        "sma50_above_200": bool(sma50 > sma200),
        "ret_6m": round(ret_6m, 4),
        "ret_12m": round(ret_12m, 4),
        "rs_6m": round(ret_6m - b6, 4),
        "rs_12m": round(ret_12m - b12, 4),
        "vol_annual": round(float(daily.std() * np.sqrt(252)), 4),
        "max_drawdown_1y": round(float((year / running_max - 1).min()), 4),
        "from_52w_high": round(float(last / year.max() - 1), 4),
        "sector": sector_of(bars.attrs.get("symbol", "")),
    }


def screen(bars_by_symbol: dict[str, pd.DataFrame], bench: pd.DataFrame) -> list[ScreenRow]:
    rows: list[ScreenRow] = []
    for sym, bars in bars_by_symbol.items():
        bars.attrs["symbol"] = sym
        m = metrics(bars, bench)
        m["sector"] = sector_of(sym)
        if m.get("bars", 0) < 210:
            rows.append(ScreenRow(sym, False, m, reason="not enough history (needs ~210 daily bars)"))
            continue
        if not (m["above_200dma"] and m["sma50_above_200"]):
            rows.append(ScreenRow(sym, False, m, reason="not in an uptrend (below 200-day or 50 < 200)"))
            continue
        rows.append(ScreenRow(sym, True, m))

    eligible = [r for r in rows if r.eligible]
    if eligible:
        frame = pd.DataFrame({
            "rs_12m": [r.metrics["rs_12m"] for r in eligible],
            "rs_6m": [r.metrics["rs_6m"] for r in eligible],
            "low_vol": [-r.metrics["vol_annual"] for r in eligible],
            "shallow_dd": [r.metrics["max_drawdown_1y"] for r in eligible],   # closer to 0 is better
            "near_high": [r.metrics["from_52w_high"] for r in eligible],      # closer to 0 is better
        })
        pct = frame.rank(pct=True)
        scores = sum(pct[k] * w for k, w in WEIGHTS.items()) * 100
        for r, sc in zip(eligible, scores):
            r.score = round(float(sc), 2)
        for i, r in enumerate(sorted(eligible, key=lambda x: x.score, reverse=True), 1):
            r.rank = i
    return sorted(rows, key=lambda r: (r.rank is None, r.rank or 0, r.symbol))
