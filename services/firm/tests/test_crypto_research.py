import numpy as np
import pandas as pd

from orion.backtest.crypto_research import (
    Costs,
    Variant,
    simulate,
    summarize,
    to_frame,
    variants,
)


def bars(closes, start="2026-01-01", freq="1h"):
    idx = pd.date_range(start, periods=len(closes), freq=freq, tz="UTC", name="ts")
    c = pd.Series(closes, index=idx, dtype=float)
    o = c.shift(1).fillna(c.iloc[0])
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.001, "low": np.minimum(o, c) * 0.999,
                         "close": c, "volume": 100.0})


def test_to_frame_reads_epoch_seconds_and_dedupes():
    rows = [{"timestamp": 1767225600, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 3},
            {"timestamp": 1767225600, "open": 1, "high": 2, "low": 0.5, "close": 1.6, "volume": 3},
            {"timestamp": 1767229200, "open": 1.6, "high": 2, "low": 1, "close": 1.8}]
    df = to_frame(rows)
    assert len(df) == 2 and df["close"].iloc[0] == 1.6 and str(df.index.tz) == "UTC"
    assert df["volume"].iloc[1] == 0


def test_ema_cross_catches_a_trend_and_charges_costs():
    # flat, then a long steady rise, then a fall: one long that exits on the opposite cross
    closes = [100.0] * 400 + [100 + i * 0.5 for i in range(300)] + [250 - i * 0.8 for i in range(300)]
    v = Variant("ema20/50 1h opposite", "ema_cross", "1h", (("fast", 20), ("slow", 50), ("stop_atr", 2.0)),
                "opposite")
    trades = simulate(bars(closes), v, "BTC", Costs())
    longs = [t for t in trades if t.side == "BUY"]
    assert longs and longs[0].gross_r > 3 and longs[0].reason == "opposite"
    assert all(t.cost_r > 0 and abs(t.net_r - (t.gross_r - t.cost_r)) < 1e-3 for t in trades)
    s = summarize(v, trades, months=1.4)
    assert s.trades == len(trades) and "BTC" in s.by_coin


def test_variant_grid_is_unique_and_skips_hourly_orb():
    vs = variants()
    names = [v.name for v in vs]
    assert len(names) == len(set(names))
    assert not any(v.name.startswith("orb") and v.timeframe in ("1h", "4h") for v in vs)
    assert any(v.name.startswith("orb@london") for v in vs)


def test_setup_variant_runs_on_synthetic_bars():
    rng = np.random.default_rng(1)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.004, 1500)))
    v = Variant("ema_pullback@utc 15m fixed none", "setup", "15m", (("setup", "ema_pullback"), ("anchor", "utc")))
    trades = simulate(bars(closes, freq="15min"), v, "ETH", Costs())
    assert all(t.bars >= 1 and t.reason in ("stop", "target", "max_hold") for t in trades)
