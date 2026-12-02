"""Liquidity sweeps, supply/demand zones, fair value gaps, and exit management."""

from datetime import datetime, timedelta

import pandas as pd

from orion.config.schema import DeskConfig, FvgConfig, LiquiditySweepConfig, SupplyDemandConfig
from orion.data.candles import IST
from orion.firm.exits import manage
from orion.firm.ledger import PositionRow
from orion.quant.setups import fvg, liquidity_sweep, sd_zone
from orion.quant.zones import fair_value_gaps, supply_demand_zones, swings
from orion.quant.indicators import atr


def frame(rows: list[tuple[float, float, float, float]], start=datetime(2026, 12, 1, 9, 15, tzinfo=IST),
          step=timedelta(minutes=5)) -> pd.DataFrame:
    idx = [start + i * step for i in range(len(rows))]
    o, h, lo, c = zip(*rows)
    return pd.DataFrame({"open": o, "high": h, "low": lo, "close": c, "volume": 1000.0}, index=pd.DatetimeIndex(idx))


def chop(n: int, mid: float = 100.0, width: float = 1.0) -> list[tuple[float, float, float, float]]:
    """Sideways bars: alternating small up/down candles around `mid`."""
    out = []
    for i in range(n):
        up = i % 2 == 0
        o, c = (mid - 0.3, mid + 0.3) if up else (mid + 0.3, mid - 0.3)
        out.append((o, mid + width / 2, mid - width / 2, c))
    return out


# --------------------------------------------------------------- swings ---


def test_swings_need_confirmation():
    bars = frame([(1, 1, 0.5, 1), (1, 2, 0.5, 1), (1, 5, 0.5, 1), (1, 2, 0.5, 1), (1, 1.5, 0.5, 1)])
    highs, _ = swings(bars, n=2)
    assert highs == [(2, 5.0)]
    highs, _ = swings(bars.iloc[:4], n=2)  # only one bar after the peak: not confirmed yet
    assert highs == []


# ------------------------------------------------------- liquidity sweep ---


def sweep_session() -> pd.DataFrame:
    # Day 1: range 99.5-100.5 with one swing high at 103 (opposing liquidity for the target).
    day1 = chop(30)
    day1[10] = (100, 103, 99.8, 100.2)
    d1 = frame(day1, start=datetime(2026, 11, 30, 9, 15, tzinfo=IST))
    # Day 2: drifts, then one bar dips below the previous day's low (99.5) and closes back above it.
    day2 = chop(12, mid=100.2)
    day2.append((100.0, 100.3, 99.1, 100.1))  # long lower wick through 99.5
    d2 = frame(day2, start=datetime(2026, 12, 1, 9, 15, tzinfo=IST))
    return pd.concat([d1, d2])


def test_liquidity_sweep_of_previous_day_low_buys():
    c = liquidity_sweep(sweep_session(), "NIFTY", "NSE_INDEX", LiquiditySweepConfig())
    assert c is not None and c.side == "BUY" and c.setup == "liquidity_sweep"
    assert c.features["level_source"] == "prev_day" and c.features["level"] == 99.5
    assert c.stop < 99.1                       # beyond the sweep wick
    assert c.features["target_source"] == "structure" and c.target == 103.0


def test_a_close_beyond_the_level_is_a_breakout_not_a_sweep():
    bars = sweep_session()
    bars.iloc[-1, bars.columns.get_loc("close")] = 99.3
    assert liquidity_sweep(bars, "NIFTY", "NSE_INDEX", LiquiditySweepConfig()) is None


# ----------------------------------------------------- supply and demand ---


def demand_session() -> pd.DataFrame:
    rows = chop(45)
    rows += [(100.0, 100.3, 99.8, 100.1), (100.1, 100.3, 99.9, 100.0)]           # base: 99.8 - 100.3
    rows += [(100.0, 103.2, 99.95, 103.0)]                                        # impulse (big body)
    rows += [(103, 103.5, 102.6, 103.2), (103.2, 103.4, 102.0, 102.2), (102.2, 102.3, 101.0, 101.2)]
    rows += [(101.2, 101.4, 100.0, 101.3)]                                        # first touch, rejection close
    return frame(rows)


def test_demand_zone_first_touch_with_rejection_buys():
    bars = demand_session()
    zones = supply_demand_zones(bars, atr(bars, 14))
    assert any(z.kind == "demand" and z.lo == 99.8 and z.hi == 100.3 for z in zones)
    c = sd_zone(bars, "CRUDEOIL", "MCX", SupplyDemandConfig())
    assert c is not None and c.side == "BUY" and c.features["zone"] == "demand"
    assert c.stop < 99.8


def test_demand_zone_second_touch_is_ignored():
    bars = demand_session()
    extra = frame([(101.3, 101.6, 100.1, 101.5)], start=bars.index[-1] + timedelta(minutes=5))
    assert sd_zone(pd.concat([bars, extra]), "CRUDEOIL", "MCX", SupplyDemandConfig()) is None


# ------------------------------------------------------- fair value gap ---


def fvg_session() -> pd.DataFrame:
    rows = chop(45)
    rows += [(100.0, 100.4, 99.8, 100.3), (100.3, 102.5, 100.2, 102.4), (102.4, 103.0, 101.2, 102.9)]  # gap 100.4-101.2
    rows += [(102.9, 103.1, 102.2, 102.4), (102.4, 102.5, 100.9, 101.6)]  # retrace into the gap, bullish? no
    rows[-1] = (101.0, 101.8, 100.9, 101.6)                               # opens low, closes up: rejection
    return frame(rows)


def test_bullish_fvg_retrace_buys():
    bars = fvg_session()
    gaps = fair_value_gaps(bars, atr(bars, 14))
    assert any(g.kind == "demand" and g.lo == 100.4 and g.hi == 101.2 for g in gaps)
    c = fvg(bars, "NIFTY", "NSE_INDEX", FvgConfig())
    assert c is not None and c.side == "BUY" and c.stop < 100.4


def test_fvg_requiring_a_sweep_skips_plain_gaps():
    assert fvg(fvg_session(), "NIFTY", "NSE_INDEX", FvgConfig(require_sweep=True)) is None


# ---------------------------------------------------------------- exits ---

T0 = datetime(2026, 12, 2, 10, 0, tzinfo=IST)
BAR = timedelta(minutes=5)


def pos(**kw) -> PositionRow:
    base = dict(id="p1", desk_key="d", decision_id="x", symbol="OPT", exchange="NFO", side="BUY", qty=4,
                entry_price=100.0, stop=90.0, target=130.0, opened_at=T0, initial_stop=90.0, best_price=100.0)
    return PositionRow(**{**base, **kw})


def desk(**kw) -> DeskConfig:
    return DeskConfig(name="t", **kw)


def test_breakeven_then_breakeven_exit():
    d = desk(breakeven_at_r=1.0)
    a = manage(pos(), 111, 105, 110, d, T0 + BAR, False, BAR)       # +1.1R
    assert a.close is None and a.stop == 100.0
    a2 = manage(pos(stop=a.stop, best_price=a.best), 104, 99, 100, d, T0 + 2 * BAR, False, BAR)
    assert a2.close == (100.0, "breakeven")


def test_partial_and_trail():
    d = desk(partial_at_r=1.0, partial_pct=50, trail_start_r=1.5, trail_r=1.0)
    a = manage(pos(), 120, 101, 118, d, T0 + BAR, False, BAR)       # best 120 = +2R
    assert a.partial == (2, 110.0) and a.partial_done
    assert a.stop == 110.0                                            # 120 - 1R
    a2 = manage(pos(qty=2, stop=a.stop, best_price=a.best, partial_done=True), 112, 109, 109, d, T0 + 2 * BAR,
                False, BAR)
    assert a2.close == (110.0, "trail")


def test_single_lot_cannot_be_split():
    a = manage(pos(qty=1), 112, 101, 111, desk(partial_at_r=1.0), T0 + BAR, False, BAR)
    assert a.partial is None and a.partial_done


def test_time_stop_exits_a_trade_going_nowhere():
    d = desk(time_stop_bars=3, time_stop_min_r=0.5)
    assert manage(pos(), 103, 98, 101, d, T0 + 2 * BAR, False, BAR).close is None
    assert manage(pos(), 103, 98, 101, d, T0 + 3 * BAR, False, BAR).close == (101, "time")
    assert manage(pos(best_price=106), 103, 98, 101, d, T0 + 3 * BAR, False, BAR).close is None  # reached 0.6R


def test_stop_is_checked_before_new_highs_move_it():
    a = manage(pos(), 125, 89, 95, desk(breakeven_at_r=1.0), T0 + BAR, False, BAR)
    assert a.close == (90.0, "stop")


def test_shorts_mirror():
    p = pos(side="SELL", entry_price=100, stop=110, initial_stop=110, target=70, best_price=100)
    a = manage(p, 99, 85, 86, desk(trail_start_r=1.0, trail_r=1.0), T0 + BAR, False, BAR)
    assert a.stop == 95.0 and a.best == 85
