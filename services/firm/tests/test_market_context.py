"""VWAP reversion, index day state, relative strength, and the scanner's market-context filters."""

from datetime import datetime, timedelta

from orion.config.schema import VwapReversionConfig
from orion.quant.context import index_state, rs_allowed, session_vwap, trend_allowed
from orion.quant.setups import vwap_reversion
from tests.test_structure import chop, frame


def selloff_then_turn() -> list[tuple[float, float, float, float]]:
    """Chop around 100 for 12 bars (an hour), a hard flush to ~96, then a green turning bar."""
    rows = chop(12)
    px = 100.0
    for _ in range(6):
        rows.append((px, px + 0.1, px - 0.8, px - 0.7))
        px -= 0.7
    rows.append((px - 0.2, px + 0.4, px - 0.4, px + 0.3))  # green: closes back up
    return rows


def test_vwap_reversion_buys_a_stretched_flush_that_turns():
    bars = frame(selloff_then_turn())
    cand = vwap_reversion(bars, "X", "NSE", VwapReversionConfig(stretch_atr=1.5, rsi_extreme=30))
    assert cand is not None and cand.side == "BUY"
    assert cand.stop < cand.entry < cand.target
    assert abs(cand.target - float(session_vwap(bars).iloc[-1])) < 0.01       # targets VWAP
    assert cand.features["target_source"] == "structure"


def test_vwap_reversion_waits_for_the_turn_and_the_open():
    rows = selloff_then_turn()
    rows[-1] = (rows[-1][0], rows[-1][1], rows[-1][2], rows[-1][0] - 0.3)   # still red: no turn
    cfg = VwapReversionConfig(stretch_atr=1.5, rsi_extreme=30)
    assert vwap_reversion(frame(rows), "X", "NSE", cfg) is None
    early = frame(selloff_then_turn(), start=datetime(2026, 12, 1, 8, 0, tzinfo=frame(chop(1)).index[0].tzinfo))
    assert vwap_reversion(early, "X", "NSE", cfg.model_copy(update={"start_after_min": 300})) is None


def test_index_state_from_opening_range():
    rows = chop(6)                                  # 30-minute opening range 99.5–100.5
    assert index_state(frame(rows), "09:15", 30).state == "unknown"
    assert index_state(frame(rows + chop(3)), "09:15", 30).state == "range"
    up = rows + [(100.4, 101.5, 100.3, 101.2)]
    st = index_state(frame(up), "09:15", 30)
    assert st.state == "up" and st.or_high == 100.5
    down = rows + [(99.6, 99.7, 98.8, 99.0)]
    assert index_state(frame(down), "09:15", 30).state == "down"
    assert trend_allowed(st, "BUY") and not trend_allowed(st, "SELL")


def test_relative_strength():
    assert rs_allowed(0.8, 0.2, "BUY") and not rs_allowed(-0.1, 0.2, "BUY")
    assert rs_allowed(-1.0, -0.3, "SELL") and not rs_allowed(0.1, -0.3, "SELL")


def test_session_vwap_uses_only_today():
    yday = frame(chop(5, mid=50), start=datetime(2026, 11, 30, 9, 15, tzinfo=frame(chop(1)).index[0].tzinfo))
    both = __import__("pandas").concat([yday, frame(chop(5, mid=100))])
    assert abs(float(session_vwap(both).iloc[-1]) - 100) < 0.2
    assert timedelta  # keep import used
