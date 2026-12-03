from datetime import datetime, time, timedelta

import pandas as pd
import pytest

from orion.config.schema import EmaPullbackConfig, OrbConfig, RiskConfig, ScoringConfig
from orion.data.candles import IST, completed, parse_history
from orion.paper.charges import round_trip
from orion.config.schema import PaperBrokerConfig
from orion.quant.regime import htf_alignment, read_regime, regime_fit
from orion.quant.scoring import score, size
from orion.quant.setups import ema_pullback, orb

from .helpers import SESSION, at, bars_from, flat_days


def orb_session(breakout_close: float = 101.5, breakout_volume: float = 5000.0) -> pd.DataFrame:
    rows = flat_days(4, SESSION)
    rows += [
        (at(9, 15), 100.2, 101.0, 100.0, 100.6, 2000),
        (at(9, 20), 100.6, 100.9, 100.3, 100.5, 1500),
        (at(9, 25), 100.5, 100.8, 100.1, 100.7, 1500),
        (at(9, 30), 100.7, 101.6, 100.6, breakout_close, breakout_volume),
    ]
    return bars_from(rows)


# ---------------------------------------------------------------- candles --


def test_parse_history_accepts_iso_and_epoch():
    iso = parse_history([{"timestamp": "2026-11-26 09:15:00+05:30", "open": 1, "high": 2, "low": 0.5, "close": 1.5,
                          "volume": 10}])
    epoch = parse_history([{"timestamp": int(at(9, 15).timestamp()), "open": 1, "high": 2, "low": 0.5, "close": 1.5,
                            "volume": 10}])
    assert iso.index[0] == epoch.index[0] == at(9, 15)


def test_completed_drops_forming_bar():
    bars = orb_session()
    assert completed(bars, "5m", at(9, 34, )).index[-1] == at(9, 25)
    assert completed(bars, "5m", at(9, 35)).index[-1] == at(9, 30)


# ---------------------------------------------------------------- setups ---


def test_orb_long_breakout():
    c = orb(orb_session(), "TEST", "NSE", OrbConfig())
    assert c is not None and c.side == "BUY" and c.setup == "orb"
    assert c.entry == 101.5
    assert c.stop >= 100.0  # never below the opening range low
    assert c.target == pytest.approx(c.entry + 2.0 * (c.entry - c.stop), abs=0.02)
    assert c.features["range_high"] == 101.0 and c.features["range_low"] == 100.0


def test_orb_ignores_close_inside_range_and_late_breakouts():
    assert orb(orb_session(breakout_close=100.9), "TEST", "NSE", OrbConfig()) is None
    assert orb(orb_session(), "TEST", "NSE", OrbConfig(valid_until="09:25")) is None


def test_orb_only_first_breakout_counts():
    bars = orb_session()
    nxt = bars_from([(at(9, 35), 101.5, 102.0, 101.4, 101.9, 3000)])
    assert orb(pd.concat([bars, nxt]), "TEST", "NSE", OrbConfig()) is None


def test_orb_disabled():
    assert orb(orb_session(), "TEST", "NSE", OrbConfig(enabled=False)) is None


def uptrend_with_pullback() -> pd.DataFrame:
    rows, t, p = [], datetime(2026, 11, 26, 9, 15, tzinfo=IST) - timedelta(minutes=5 * 120), 100.0
    for i in range(118):
        p += 0.25
        rows.append((t, p - 0.1, p + 0.2, p - 0.3, p, 1000))
        t += timedelta(minutes=5)
    # pullback bar touching the fast EMA, then a bullish bar closing above its high
    rows.append((t, p, p + 0.1, p - 2.2, p - 1.5, 1000))
    t += timedelta(minutes=5)
    rows.append((t, p - 1.4, p + 0.6, p - 1.5, p + 0.5, 1500))
    return bars_from(rows)


def test_ema_pullback_long():
    c = ema_pullback(uptrend_with_pullback(), "TEST", "NSE", EmaPullbackConfig(min_adx=15))
    assert c is not None and c.side == "BUY"
    assert c.stop < c.entry < c.target
    assert c.features["ema_fast"] > c.features["ema_slow"]


def test_ema_pullback_needs_a_trend():
    flat = bars_from(flat_days(4, SESSION))
    assert ema_pullback(flat, "TEST", "NSE", EmaPullbackConfig()) is None


def test_ema_pullback_disabled():
    assert ema_pullback(uptrend_with_pullback(), "TEST", "NSE", EmaPullbackConfig(enabled=False)) is None


def _why_pullback(bars, cfg=None) -> list[str]:
    why: list[str] = []
    assert ema_pullback(bars, "TEST", "NSE", cfg or EmaPullbackConfig(min_adx=15), why) is None
    return why


def test_ema_pullback_says_why_it_did_not_fire():
    """Each miss carries one plain reason, for the scan trace."""
    assert _why_pullback(uptrend_with_pullback(), EmaPullbackConfig(enabled=False)) == ["setup disabled"]
    assert _why_pullback(uptrend_with_pullback().head(30))[0].startswith("only 30 bars")
    flat = bars_from(flat_days(4, SESSION))
    assert _why_pullback(flat, EmaPullbackConfig())[0].startswith("no trend: ADX")
    trend = uptrend_with_pullback().iloc[:-2]  # steady climb, never touched the EMA
    assert "no pullback" in _why_pullback(trend)[0]
    no_confirm = uptrend_with_pullback().iloc[:-1]  # the pullback bar itself: closed red
    assert "closed red" in _why_pullback(no_confirm)[0] or "not above EMA" in _why_pullback(no_confirm)[0]
    # a fired setup leaves `why` empty
    why: list[str] = []
    assert ema_pullback(uptrend_with_pullback(), "TEST", "NSE", EmaPullbackConfig(min_adx=15), why) and why == []


def test_orb_says_why_it_did_not_fire():
    why: list[str] = []
    assert orb(orb_session(breakout_close=100.9), "TEST", "NSE", OrbConfig(), why=why) is None
    assert why and why[0].startswith("close 100.90 inside the opening range")
    why = []
    assert orb(orb_session(), "TEST", "NSE", OrbConfig(valid_until="09:25"), why=why) is None
    assert why == ["past the 09:25 cut-off"]


# ---------------------------------------------------------------- regime ---


def test_regime_on_trend_and_flat():
    assert read_regime(uptrend_with_pullback()).regime in ("trending_up", "transitional")
    assert read_regime(bars_from(flat_days(4, SESSION))).regime == "ranging"
    assert regime_fit("trending_up", "BUY") == 100 and regime_fit("trending_up", "SELL") == 0
    assert htf_alignment(uptrend_with_pullback(), "BUY") == 100


# ---------------------------------------------------------------- scoring --


def test_score_is_weighted_sum():
    s = score(ScoringConfig(), setup_quality=80, regime_fit=100, htf_alignment=50)
    assert s.total == pytest.approx(0.5 * 80 + 0.3 * 100 + 0.2 * 50)


def test_size_respects_risk_and_notional_caps():
    risk = RiskConfig()  # 0.5% risk, 20% notional
    assert size(risk, 1_000_000, 100, 99) == 2000  # notional cap: 200000/100
    assert size(risk, 1_000_000, 100, 95) == 1000  # risk cap: 5000/5
    assert size(risk, 1_000_000, 100, 100) == 0


# ---------------------------------------------------------------- charges --


def test_round_trip_charges_by_hand():
    c = round_trip(PaperBrokerConfig(), side="BUY", qty=100, entry=1000, exit=1010)
    buy, sell = 100_000, 101_000
    brokerage = 20 + 20  # 0.03% of each leg exceeds ₹20, so the cap applies
    stt = sell * 0.025 / 100
    exch = (buy + sell) * 0.00297 / 100
    sebi = (buy + sell) * 0.0001 / 100
    stamp = buy * 0.003 / 100
    gst = (brokerage + exch + sebi) * 0.18
    assert c.total == pytest.approx(brokerage + stt + exch + sebi + stamp + gst, abs=0.05)
    assert c.brokerage == 40 and c.stt == pytest.approx(25.25)


def test_resample_anchors_buckets_at_the_session_open():
    from orion.data.candles import resample
    rows = []
    t = at(9, 15)
    for i in range(24):  # 09:15 .. 11:10 in 5m bars
        rows.append((t, 100 + i, 101 + i, 99 + i, 100.5 + i, 10))
        t += timedelta(minutes=5)
    hourly = resample(bars_from(rows), "1h", "09:15")
    assert list(hourly.index[:2]) == [at(9, 15), at(10, 15)]  # NSE hourly bars start at :15
    first = hourly.iloc[0]
    assert (first.open, first.high, first.low, first.close, first.volume) == (100, 112, 99, 111.5, 120)
    q = resample(bars_from(rows), "15m", "09:00")
    assert q.index[0] == at(9, 15) and q.iloc[0].volume == 30
