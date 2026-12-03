"""Setup detectors. Each looks at completed bars and returns at most one Candidate.

A setup proposes; it never trades. Entry is the signal bar's close, stop and
target are absolute prices, and `quality` (0-100) is the setup's own view of
how clean the signal is. Scoring, review and the risk gate decide the rest.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Any, Literal

import pandas as pd

from orion.config.schema import (EmaPullbackConfig, FvgConfig, LiquiditySweepConfig, OrbConfig, SupplyDemandConfig,
                                 VwapReversionConfig)
from orion.quant.context import session_vwap, today
from orion.quant.indicators import adx, atr, ema, last, rsi
from orion.quant.zones import (Level, fair_value_gaps, liquidity_levels, nearest_target, previous_day,
                               supply_demand_zones, swings, touched_since, untaken)

Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class Candidate:
    setup: str
    symbol: str
    exchange: str
    side: Side
    bar_ts: datetime
    entry: float
    stop: float
    target: float
    quality: float
    features: dict[str, Any] = field(default_factory=dict)

    @property
    def risk_per_share(self) -> float:
        return abs(self.entry - self.stop)


def _clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def _hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def _no(why: list[str] | None, reason: str) -> None:
    """No setup on this bar: say why (for the scan trace) and return None."""
    if why is not None:
        why.append(reason)
    return None


def _px(x: float) -> str:
    return f"{x:,.2f}"


def _pullback_miss(cfg: EmaPullbackConfig, bar, prev, f: float, s: float, atr_v: float) -> str:
    """Which ema_pullback condition failed on this bar, in words."""
    reach = cfg.pullback_atr * atr_v
    if f > s:
        if bar.close <= f:
            return f"uptrend, but close {_px(bar.close)} is not above EMA{cfg.fast_ema} {_px(f)}"
        low = min(bar.low, prev.low)
        if low > f + reach:
            return (f"uptrend, no pullback: low {_px(low)} stayed {(low - f) / atr_v:.1f} ATR above "
                    f"EMA{cfg.fast_ema} (needs ≤ {cfg.pullback_atr:g})")
        if bar.close <= bar.open:
            return "uptrend pullback, but the signal bar closed red"
        return f"uptrend pullback, no confirmation: close {_px(bar.close)} ≤ previous high {_px(prev.high)}"
    if not cfg.allow_shorts:
        return f"downtrend (EMA{cfg.fast_ema} below EMA{cfg.slow_ema}); shorts are off"
    if bar.close >= f:
        return f"downtrend, but close {_px(bar.close)} is not below EMA{cfg.fast_ema} {_px(f)}"
    high = max(bar.high, prev.high)
    if high < f - reach:
        return (f"downtrend, no pullback: high {_px(high)} stayed {(f - high) / atr_v:.1f} ATR below "
                f"EMA{cfg.fast_ema} (needs ≤ {cfg.pullback_atr:g})")
    if bar.close >= bar.open:
        return "downtrend pullback, but the signal bar closed green"
    return f"downtrend pullback, no confirmation: close {_px(bar.close)} ≥ previous low {_px(prev.low)}"


def ema_pullback(bars: pd.DataFrame, symbol: str, exchange: str, cfg: EmaPullbackConfig,
                 why: list[str] | None = None) -> Candidate | None:
    need = max(cfg.slow_ema, cfg.atr_period) + 5
    if not cfg.enabled:
        return _no(why, "setup disabled")
    if len(bars) < need:
        return _no(why, f"only {len(bars)} bars, needs {need}")
    fast = ema(bars, cfg.fast_ema)
    slow = ema(bars, cfg.slow_ema)
    a = atr(bars, cfg.atr_period)
    d = adx(bars, 14)["adx"]
    bar, prev = bars.iloc[-1], bars.iloc[-2]
    f, s, atr_v, adx_v = float(fast.iloc[-1]), float(slow.iloc[-1]), last(a), last(d)
    if any(math.isnan(x) for x in (f, s, atr_v, adx_v)) or atr_v <= 0:
        return _no(why, "indicators not ready")
    if adx_v < cfg.min_adx:
        return _no(why, f"no trend: ADX {adx_v:.1f} < {cfg.min_adx:g}")

    side: Side | None = None
    # The pullback may be the signal bar itself or the bar before it (then this bar confirms).
    touched_low = min(bar.low, prev.low)
    touched_high = max(bar.high, prev.high)
    if f > s and bar.close > f and touched_low <= f + cfg.pullback_atr * atr_v and bar.close > bar.open \
            and bar.close > prev.high:
        side = "BUY"
    elif cfg.allow_shorts and f < s and bar.close < f and touched_high >= f - cfg.pullback_atr * atr_v \
            and bar.close < bar.open and bar.close < prev.low:
        side = "SELL"
    if side is None:
        return _no(why, _pullback_miss(cfg, bar, prev, f, s, atr_v))

    entry = float(bar.close)
    stop_dist = cfg.stop_atr * atr_v
    stop = entry - stop_dist if side == "BUY" else entry + stop_dist
    target = entry + cfg.target_r * stop_dist if side == "BUY" else entry - cfg.target_r * stop_dist
    separation_atr = abs(f - s) / atr_v
    quality = _clamp(40 + (adx_v - cfg.min_adx) * 2.0 + min(separation_atr, 3) * 10)
    return Candidate(
        setup="ema_pullback", symbol=symbol, exchange=exchange, side=side, bar_ts=bars.index[-1].to_pydatetime(),
        entry=round(entry, 2), stop=round(stop, 2), target=round(target, 2), quality=round(quality, 1),
        features={"ema_fast": round(f, 2), "ema_slow": round(s, 2), "atr": round(atr_v, 3),
                  "adx": round(adx_v, 1), "ema_separation_atr": round(separation_atr, 2)},
    )


def orb(bars: pd.DataFrame, symbol: str, exchange: str, cfg: OrbConfig, *, market_open: str = "09:15",
        why: list[str] | None = None) -> Candidate | None:
    """Opening-range breakout on today's bars. `bars` must include prior days for ATR."""
    if not cfg.enabled:
        return _no(why, "setup disabled")
    if bars.empty:
        return _no(why, "no bars")
    last_ts = bars.index[-1]
    day = bars[bars.index.date == last_ts.date()]
    open_t = _hhmm(market_open)
    range_end = (datetime.combine(last_ts.date(), open_t) + pd.Timedelta(minutes=cfg.range_minutes)).time()
    opening = day[(day.index.time >= open_t) & (day.index.time < range_end)]
    after = day[day.index.time >= range_end]
    if opening.empty:
        return _no(why, "no opening-range bars today")
    if after.empty:
        return _no(why, f"opening range still forming (until {range_end:%H:%M})")
    if last_ts.time() > _hhmm(cfg.valid_until):
        return _no(why, f"past the {cfg.valid_until} cut-off")
    atr_v = last(atr(bars, cfg.atr_period))
    if math.isnan(atr_v) or atr_v <= 0:
        return _no(why, "indicators not ready")

    hi, lo = float(opening["high"].max()), float(opening["low"].min())
    width_atr = (hi - lo) / atr_v
    if width_atr > cfg.max_range_atr:
        return _no(why, f"opening range too wide: {width_atr:.1f} ATR > {cfg.max_range_atr:g}")
    buffer = cfg.buffer_atr * atr_v
    bar = after.iloc[-1]
    earlier = after.iloc[:-1]
    # Only the first close beyond the range counts; later ones are chases.
    broke_up_before = bool((earlier["close"] > hi + buffer).any())
    broke_down_before = bool((earlier["close"] < lo - buffer).any())

    side: Side | None = None
    if bar.close > hi + buffer and not broke_up_before:
        side = "BUY"
    elif cfg.allow_shorts and bar.close < lo - buffer and not broke_down_before:
        side = "SELL"
    if side is None:
        if broke_up_before or broke_down_before:
            return _no(why, "range already broken earlier today; later closes are chases")
        return _no(why, f"close {_px(bar.close)} inside the opening range {_px(lo)}–{_px(hi)}")

    entry = float(bar.close)
    if side == "BUY":
        stop = max(lo, entry - cfg.max_stop_atr * atr_v)
        target = entry + cfg.target_r * (entry - stop)
    else:
        stop = min(hi, entry + cfg.max_stop_atr * atr_v)
        target = entry - cfg.target_r * (stop - entry)

    avg_vol = float(day["volume"].iloc[:-1].mean()) if len(day) > 1 else float(bar.volume)
    rel_vol = float(bar.volume) / avg_vol if avg_vol > 0 else 1.0
    quality = _clamp(45 + min(rel_vol, 3) * 12 - max(width_atr - 1, 0) * 8)
    return Candidate(
        setup="orb", symbol=symbol, exchange=exchange, side=side, bar_ts=last_ts.to_pydatetime(),
        entry=round(entry, 2), stop=round(stop, 2), target=round(target, 2), quality=round(quality, 1),
        features={"range_high": round(hi, 2), "range_low": round(lo, 2), "range_width_atr": round(width_atr, 2),
                  "atr": round(atr_v, 3), "relative_volume": round(rel_vol, 2)},
    )


# ------------------------------------------------------- structure setups --

_LEVEL_WEIGHT = {"prev_day": 3.0, "equal": 2.0, "swing": 1.0}


def _opposing_levels(bars: pd.DataFrame, end: int, side: Side, atr_v: float, lookback: int = 120) -> list[float]:
    """Where the trade would likely meet resting orders: untaken swing highs/lows and the previous day's."""
    levels = liquidity_levels(bars, atr_v, lookback=lookback, end=end)
    want = "high" if side == "BUY" else "low"
    return [lv.price for lv in levels if lv.kind == want and untaken(bars, lv, end)]


def _finish(setup: str, bars: pd.DataFrame, symbol: str, exchange: str, side: Side, stop: float, atr_v: float,
            cfg, targets: list[float], quality: float, features: dict, why: list[str] | None = None) -> Candidate | None:
    bar = bars.iloc[-1]
    entry = float(bar.close)
    dist = abs(entry - stop)
    if dist < cfg.min_stop_atr * atr_v:
        dist = cfg.min_stop_atr * atr_v
        stop = entry - dist if side == "BUY" else entry + dist
    if dist > cfg.max_stop_atr * atr_v:
        return _no(why, f"{side} signal, but the stop is {dist / atr_v:.1f} ATR away (max {cfg.max_stop_atr:g})")
    if (side == "BUY" and stop >= entry) or (side == "SELL" and stop <= entry):
        return _no(why, f"{side} signal, but the stop is on the wrong side of entry")
    target, source = None, "R"
    if cfg.structure_target:
        target = nearest_target(entry, side, targets, cfg.min_target_r * dist)
        source = "structure" if target is not None else "R"
    if target is None:
        target = entry + cfg.target_r * dist if side == "BUY" else entry - cfg.target_r * dist
    return Candidate(
        setup=setup, symbol=symbol, exchange=exchange, side=side, bar_ts=bars.index[-1].to_pydatetime(),
        entry=round(entry, 2), stop=round(stop, 2), target=round(target, 2), quality=round(_clamp(quality), 1),
        features={**features, "atr": round(atr_v, 3), "stop_atr": round(dist / atr_v, 2),
                  "target_r": round(abs(target - entry) / dist, 2), "target_source": source},
    )


def liquidity_sweep(bars: pd.DataFrame, symbol: str, exchange: str, cfg: LiquiditySweepConfig,
                    why: list[str] | None = None) -> Candidate | None:
    if not cfg.enabled:
        return _no(why, "setup disabled")
    if len(bars) < max(40, cfg.atr_period + 5):
        return _no(why, f"only {len(bars)} bars, needs {max(40, cfg.atr_period + 5)}")
    atr_v = last(atr(bars, cfg.atr_period))
    if math.isnan(atr_v) or atr_v <= 0:
        return _no(why, "indicators not ready")
    end = len(bars) - 1
    bar = bars.iloc[-1]
    rng = float(bar.high - bar.low)
    if rng <= 0:
        return _no(why, "flat bar")
    allowed = {"prev_day": cfg.use_prev_day, "equal": cfg.use_equal, "swing": cfg.use_swing}
    levels = [lv for lv in liquidity_levels(bars, atr_v, swing_n=cfg.swing_bars, lookback=cfg.lookback_bars,
                                            equal_tol_atr=cfg.equal_tolerance_atr, end=end)
              if allowed.get(lv.source) and untaken(bars, lv, end)]
    best: tuple[float, Level, Side, float] | None = None
    for lv in levels:
        if lv.kind == "low" and bar.low < lv.price < bar.close and lv.price - bar.low <= cfg.max_sweep_atr * atr_v:
            wick = (min(bar.open, bar.close) - bar.low) / rng
            side: Side = "BUY"
        elif cfg.allow_shorts and lv.kind == "high" and bar.close < lv.price < bar.high \
                and bar.high - lv.price <= cfg.max_sweep_atr * atr_v:
            wick = (bar.high - max(bar.open, bar.close)) / rng
            side = "SELL"
        else:
            continue
        if wick < cfg.min_wick_frac:
            continue
        weight = _LEVEL_WEIGHT[lv.source] + 0.5 * (lv.touches - 1)
        if best is None or weight > best[0]:
            best = (weight, lv, side, wick)
    if best is None:
        return _no(why, f"no sweep and close-back of any of {len(levels)} untaken levels with a rejection wick")
    weight, lv, side, wick = best
    buf = cfg.stop_buffer_atr * atr_v
    stop = float(bar.low) - buf if side == "BUY" else float(bar.high) + buf
    quality = 35 + weight * 10 + wick * 25
    return _finish("liquidity_sweep", bars, symbol, exchange, side, stop, atr_v, cfg,
                   _opposing_levels(bars, end, side, atr_v, cfg.lookback_bars), quality,
                   {"level": round(lv.price, 2), "level_source": lv.source, "level_touches": lv.touches,
                    "wick_frac": round(wick, 2)}, why)


def sd_zone(bars: pd.DataFrame, symbol: str, exchange: str, cfg: SupplyDemandConfig,
            why: list[str] | None = None) -> Candidate | None:
    if not cfg.enabled:
        return _no(why, "setup disabled")
    if len(bars) < max(40, cfg.atr_period + 5):
        return _no(why, f"only {len(bars)} bars, needs {max(40, cfg.atr_period + 5)}")
    a = atr(bars, cfg.atr_period)
    atr_v = last(a)
    if math.isnan(atr_v) or atr_v <= 0:
        return _no(why, "indicators not ready")
    end = len(bars) - 1
    bar = bars.iloc[-1]
    zones = supply_demand_zones(bars, a, base_max_bars=cfg.base_max_bars, base_max_atr=cfg.base_max_atr,
                                impulse_atr=cfg.impulse_atr, lookback=cfg.lookback_bars, end=end)
    for z in sorted(zones, key=lambda z: z.created, reverse=True):  # newest first
        if cfg.fresh_only and touched_since(bars, z, end):
            continue
        if z.kind == "demand" and bar.low <= z.hi and bar.high >= z.lo:
            ok = bar.close > z.hi and bar.close > bar.open if cfg.require_rejection else bar.close > z.lo
            side: Side = "BUY"
            stop = z.lo - cfg.stop_buffer_atr * atr_v
        elif cfg.allow_shorts and z.kind == "supply" and bar.high >= z.lo and bar.low <= z.hi:
            ok = bar.close < z.lo and bar.close < bar.open if cfg.require_rejection else bar.close < z.hi
            side = "SELL"
            stop = z.hi + cfg.stop_buffer_atr * atr_v
        else:
            continue
        if not ok:
            continue
        opposing = [o.lo if side == "BUY" else o.hi for o in zones
                    if o.kind == ("supply" if side == "BUY" else "demand")]
        quality = 40 + min(z.strength, 4) * 8 + (10 if not touched_since(bars, z, end) else 0)
        return _finish("sd_zone", bars, symbol, exchange, side, stop, atr_v, cfg,
                       opposing + _opposing_levels(bars, end, side, atr_v, cfg.lookback_bars), quality,
                       {"zone_lo": round(z.lo, 2), "zone_hi": round(z.hi, 2), "zone": z.kind,
                        "impulse_atr": round(z.strength, 2), "zone_age_bars": end - z.created}, why)
    return _no(why, f"no rejection from any of {len(zones)} supply/demand zones on this bar")


def _swept_before(bars: pd.DataFrame, i: int, side: Side, window: int = 20) -> bool:
    """Did the bars just before displacement bar i take out a recent swing on the other side?"""
    pre = bars.iloc[max(0, i - 3 - window):max(0, i - 3)]
    run = bars.iloc[max(0, i - 3):i]
    if pre.empty or run.empty:
        return False
    return bool(run["low"].min() < pre["low"].min()) if side == "BUY" else bool(run["high"].max() > pre["high"].max())


def fvg(bars: pd.DataFrame, symbol: str, exchange: str, cfg: FvgConfig,
        why: list[str] | None = None) -> Candidate | None:
    if not cfg.enabled:
        return _no(why, "setup disabled")
    if len(bars) < max(40, cfg.atr_period + 5):
        return _no(why, f"only {len(bars)} bars, needs {max(40, cfg.atr_period + 5)}")
    a = atr(bars, cfg.atr_period)
    atr_v = last(a)
    if math.isnan(atr_v) or atr_v <= 0:
        return _no(why, "indicators not ready")
    end = len(bars) - 1
    bar = bars.iloc[-1]
    gaps = fair_value_gaps(bars, a, min_gap_atr=cfg.min_gap_atr, lookback=cfg.lookback_bars, end=end)
    for g in sorted(gaps, key=lambda g: g.created, reverse=True):
        if end - g.created > cfg.max_age_bars or touched_since(bars, g, end):
            continue  # stale, or not the first retrace
        if g.kind == "demand" and bar.low <= g.hi:
            ok = bar.close > g.lo and (bar.close > bar.open or not cfg.require_rejection)
            side: Side = "BUY"
            stop = min(g.lo, float(bar.low)) - cfg.stop_buffer_atr * atr_v
        elif cfg.allow_shorts and g.kind == "supply" and bar.high >= g.lo:
            ok = bar.close < g.hi and (bar.close < bar.open or not cfg.require_rejection)
            side = "SELL"
            stop = max(g.hi, float(bar.high)) + cfg.stop_buffer_atr * atr_v
        else:
            continue
        if not ok:
            continue
        swept = _swept_before(bars, g.created, side)
        if cfg.require_sweep and not swept:
            continue
        quality = 40 + min(g.strength, 2) * 10 + (15 if swept else 0)
        return _finish("fvg", bars, symbol, exchange, side, stop, atr_v, cfg,
                       _opposing_levels(bars, end, side, atr_v), quality,
                       {"gap_lo": round(g.lo, 2), "gap_hi": round(g.hi, 2), "gap_atr": round(g.strength, 2),
                        "gap_age_bars": end - g.created, "after_sweep": swept}, why)
    return _no(why, f"no first retrace into any of {len(gaps)} fair value gaps on this bar")


#: One-line definitions given to the reviewing agents with each candidate.
DESCRIPTIONS: dict[str, str] = {
    "ema_pullback": "Trend continuation: in an uptrend (fast EMA above slow, ADX high enough) price pulled back "
                    "to the fast EMA and this bar closed back up beyond the previous bar (mirror for shorts).",
    "orb": "Opening-range breakout: the first close beyond the opening range's high/low.",
    "liquidity_sweep": "Liquidity sweep (stop run): price traded beyond a known level where stops rest "
                       "(previous-day high/low, equal highs/lows or the latest swing) and closed back inside with "
                       "a rejection wick. The trade fades the sweep; the stop sits beyond the sweep's wick; the "
                       "target is the nearest untaken liquidity on the other side when far enough.",
    "sd_zone": "Supply/demand zone: the first return to a small-candle base that price left with a large "
               "impulse candle, with a rejection close out of the zone. Stop beyond the zone.",
    "fvg": "Fair value gap: a three-candle imbalance left by a displacement move; this bar is the first retrace "
           "into the gap and closed back in the displacement's direction. Stronger when the displacement "
           "followed a liquidity sweep (after_sweep).",
}


def vwap_reversion(bars: pd.DataFrame, symbol: str, exchange: str, cfg: VwapReversionConfig, *,
                   market_open: str = "09:15", why: list[str] | None = None) -> Candidate | None:
    if not cfg.enabled:
        return _no(why, "setup disabled")
    if len(bars) < cfg.atr_period + 5:
        return _no(why, f"only {len(bars)} bars, needs {cfg.atr_period + 5}")
    t = today(bars)
    first = t.index[0]
    h, m = _hhmm(market_open).hour, _hhmm(market_open).minute
    if bars.index[-1] < first.replace(hour=h, minute=m) + pd.Timedelta(minutes=cfg.start_after_min):
        return _no(why, f"waits {cfg.start_after_min} min after the open")
    vw = session_vwap(bars)
    atr_v = last(atr(bars, cfg.atr_period))
    r = last(rsi(bars, cfg.rsi_period))
    if vw.empty or math.isnan(atr_v) or atr_v <= 0 or math.isnan(r):
        return _no(why, "indicators not ready")
    bar = bars.iloc[-1]
    v = float(vw.iloc[-1])
    stretch = (float(bar.close) - v) / atr_v
    if stretch <= -cfg.stretch_atr and r <= cfg.rsi_extreme and (not cfg.require_reversal or bar.close > bar.open):
        side: Side = "BUY"
        stop = float(bar.low) - cfg.stop_buffer_atr * atr_v
    elif cfg.allow_shorts and stretch >= cfg.stretch_atr and r >= 100 - cfg.rsi_extreme \
            and (not cfg.require_reversal or bar.close < bar.open):
        side = "SELL"
        stop = float(bar.high) + cfg.stop_buffer_atr * atr_v
    else:
        return _no(why, f"not stretched enough: {stretch:+.1f} ATR from VWAP (needs ±{cfg.stretch_atr:g}), RSI {r:.0f}")
    quality = 45 + (abs(stretch) - cfg.stretch_atr) * 20 + (cfg.rsi_extreme - min(r, 100 - r)) * 1.5
    cand = _finish("vwap_reversion", bars, symbol, exchange, side, stop, atr_v,
                   cfg.model_copy(update={"structure_target": True}), [v], quality,
                   {"vwap": round(v, 2), "stretch_atr": round(stretch, 2), "rsi": round(r, 1)}, why)
    if cand is None:
        return None
    if cand.features["target_source"] != "structure":  # VWAP too close for the minimum reward
        return _no(why, "VWAP too close for the minimum reward")
    return cand


def detect(setup_key: str, bars: pd.DataFrame, symbol: str, exchange: str, cfg: Any, market_open: str,
           why: list[str] | None = None) -> Candidate | None:
    """The setup's candidate on the last bar, or None. Pass `why` to collect the reason there is none."""
    if setup_key == "ema_pullback":
        return ema_pullback(bars, symbol, exchange, cfg, why)
    if setup_key == "orb":
        return orb(bars, symbol, exchange, cfg, market_open=market_open, why=why)
    if setup_key == "liquidity_sweep":
        return liquidity_sweep(bars, symbol, exchange, cfg, why)
    if setup_key == "sd_zone":
        return sd_zone(bars, symbol, exchange, cfg, why)
    if setup_key == "fvg":
        return fvg(bars, symbol, exchange, cfg, why)
    if setup_key == "vwap_reversion":
        return vwap_reversion(bars, symbol, exchange, cfg, market_open=market_open, why=why)
    raise KeyError(f"Unknown setup '{setup_key}'")
