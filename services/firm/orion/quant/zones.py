"""Price-structure primitives: swings, liquidity levels, supply/demand zones and fair value gaps.

All functions look only at the bars they are given (completed bars), so the
same code serves live scans and replays without look-ahead. A swing is
confirmed only `n` bars after it prints.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd


@dataclass(frozen=True)
class Level:
    """A price where resting orders likely sit (stops above highs / below lows)."""

    price: float
    kind: str        # "high" (buy-side liquidity) or "low" (sell-side liquidity)
    source: str      # "prev_day", "equal", "swing"
    touches: int = 1
    since: int = 0   # bar index from which the level must stay untaken to still hold liquidity


@dataclass(frozen=True)
class Zone:
    """A price band: demand (expect buyers) or supply (expect sellers)."""

    lo: float
    hi: float
    kind: str        # "demand" or "supply"
    created: int     # index of the bar that completed the zone
    strength: float  # how violently price left it, in ATRs


def swings(bars: pd.DataFrame, n: int = 2) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Fractal swing highs and lows: a bar whose high (low) is the extreme of n bars either side.
    Only swings confirmed by n later bars are returned."""
    highs, lows = [], []
    h, lo = bars["high"].to_numpy(), bars["low"].to_numpy()
    for i in range(n, len(bars) - n):
        window_h = h[i - n:i + n + 1]
        window_l = lo[i - n:i + n + 1]
        if h[i] == window_h.max() and (window_h == h[i]).sum() == 1:
            highs.append((i, float(h[i])))
        if lo[i] == window_l.min() and (window_l == lo[i]).sum() == 1:
            lows.append((i, float(lo[i])))
    return highs, lows


def previous_day(bars: pd.DataFrame, day: date) -> tuple[float, float] | None:
    prior = bars[bars.index.date < day]
    if prior.empty:
        return None
    last_day = prior.index[-1].date()
    d = prior[prior.index.date == last_day]
    return float(d["high"].max()), float(d["low"].min())


def liquidity_levels(bars: pd.DataFrame, atr_v: float, *, swing_n: int = 2, lookback: int = 120,
                     equal_tol_atr: float = 0.15, end: int | None = None) -> list[Level]:
    """Levels known before bar `end` (default: the last bar): previous-day high/low, equal highs/lows
    (two or more swings within a tolerance) and the most recent untaken swing high/low."""
    end = len(bars) - 1 if end is None else end
    off = max(0, end - lookback)
    hist = bars.iloc[off:end]
    out: list[Level] = []
    if hist.empty:
        return out
    day = bars.index[end].date()
    pd_hl = previous_day(bars.iloc[:end + 1], day)
    if pd_hl:
        today_start = int((bars.index.date < day).sum())
        out += [Level(pd_hl[0], "high", "prev_day", 1, today_start), Level(pd_hl[1], "low", "prev_day", 1, today_start)]
    sh, sl = swings(hist, swing_n)
    tol = equal_tol_atr * atr_v
    for pts, kind in ((sh, "high"), (sl, "low")):
        pts_sorted = sorted(pts, key=lambda x: x[1])
        used: set[int] = set()
        for i, (_, p) in enumerate(pts_sorted):
            if i in used:
                continue
            group = [j for j in range(i, len(pts_sorted)) if abs(pts_sorted[j][1] - p) <= tol]
            if len(group) >= 2:
                used.update(group)
                prices = [pts_sorted[j][1] for j in group]
                level = max(prices) if kind == "high" else min(prices)
                last_idx = max(pts_sorted[j][0] for j in group)
                out.append(Level(level, kind, "equal", len(group), off + last_idx + 1))
        if pts:  # the latest swing on each side
            out.append(Level(pts[-1][1], kind, "swing", 1, off + pts[-1][0] + 1))
    return out


def untaken(bars: pd.DataFrame, lv: Level, end: int) -> bool:
    """True if no bar from lv.since up to (not including) `end` traded beyond the level."""
    seg = bars.iloc[lv.since:end]
    if seg.empty:
        return True
    return bool(seg["high"].max() < lv.price) if lv.kind == "high" else bool(seg["low"].min() > lv.price)


def supply_demand_zones(bars: pd.DataFrame, atr_s: pd.Series, *, base_max_bars: int = 3,
                        base_max_atr: float = 0.8, impulse_atr: float = 1.5, lookback: int = 150,
                        end: int | None = None) -> list[Zone]:
    """Zones formed before bar `end`: a base of 1-3 small candles followed by an impulse candle whose
    body is at least `impulse_atr` ATRs and that closes beyond the base. Demand = base before a rally,
    supply = base before a drop. Zones that price has since closed through are dropped."""
    end = len(bars) - 1 if end is None else end
    o, h, lo, c = (bars[k].to_numpy() for k in ("open", "high", "low", "close"))
    a = atr_s.to_numpy()
    zones: list[Zone] = []
    start = max(base_max_bars, end - lookback)
    for i in range(start, end):  # i = impulse bar
        atr_i = a[i - 1]
        if not atr_i == atr_i or atr_i <= 0:  # NaN
            continue
        body = c[i] - o[i]
        if abs(body) < impulse_atr * atr_i:
            continue
        for k in range(base_max_bars, 0, -1):  # widest base that qualifies
            base = range(i - k, i)
            if all(h[j] - lo[j] <= base_max_atr * atr_i for j in base):
                b_hi, b_lo = max(h[j] for j in base), min(lo[j] for j in base)
                if body > 0 and c[i] > b_hi:
                    zones.append(Zone(b_lo, b_hi, "demand", i, abs(body) / atr_i))
                elif body < 0 and c[i] < b_lo:
                    zones.append(Zone(b_lo, b_hi, "supply", i, abs(body) / atr_i))
                break
    alive = []
    for z in zones:  # invalidated if any later close (before `end`) went through the far side
        later = c[z.created + 1:end]
        broken = (later < z.lo).any() if z.kind == "demand" else (later > z.hi).any()
        if not broken:
            alive.append(z)
    return alive


def fair_value_gaps(bars: pd.DataFrame, atr_s: pd.Series, *, min_gap_atr: float = 0.25, lookback: int = 60,
                    end: int | None = None) -> list[Zone]:
    """Three-candle imbalances completed before bar `end`. Bullish: low[i] > high[i-2]; bearish:
    high[i] < low[i-2]. `created` is i. Gaps already closed through (a later close beyond the far
    edge) are dropped."""
    end = len(bars) - 1 if end is None else end
    h, lo, c = (bars[k].to_numpy() for k in ("high", "low", "close"))
    a = atr_s.to_numpy()
    gaps: list[Zone] = []
    for i in range(max(2, end - lookback), end):
        atr_i = a[i - 1]
        if not atr_i == atr_i or atr_i <= 0:
            continue
        if lo[i] - h[i - 2] >= min_gap_atr * atr_i:
            gaps.append(Zone(float(h[i - 2]), float(lo[i]), "demand", i, (lo[i] - h[i - 2]) / atr_i))
        elif lo[i - 2] - h[i] >= min_gap_atr * atr_i:
            gaps.append(Zone(float(h[i]), float(lo[i - 2]), "supply", i, (lo[i - 2] - h[i]) / atr_i))
    alive = []
    for g in gaps:
        later = c[g.created + 1:end]
        broken = (later < g.lo).any() if g.kind == "demand" else (later > g.hi).any()
        if not broken:
            alive.append(g)
    return alive


def touched_since(bars: pd.DataFrame, z: Zone, end: int) -> bool:
    """Has price traded into the zone between its creation and bar `end` (exclusive)?"""
    seg = bars.iloc[z.created + 1:end]
    if seg.empty:
        return False
    if z.kind == "demand":
        return bool((seg["low"] <= z.hi).any())
    return bool((seg["high"] >= z.lo).any())


def nearest_target(entry: float, side: str, levels: list[float], min_dist: float) -> float | None:
    """The closest opposing level at least `min_dist` away in the trade's direction."""
    if side == "BUY":
        above = [p for p in levels if p >= entry + min_dist]
        return min(above) if above else None
    below = [p for p in levels if p <= entry - min_dist]
    return max(below) if below else None
