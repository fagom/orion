"""The Parquet candle store behaves like the Postgres one."""

from datetime import datetime, timedelta

import pandas as pd

from orion.data.candles import IST, CandleStore, ParquetCandleStore


def bars(start: datetime, n: int, base: float = 100.0) -> pd.DataFrame:
    idx = pd.DatetimeIndex([start + timedelta(minutes=i) for i in range(n)])
    c = [base + i for i in range(n)]
    return pd.DataFrame({"open": c, "high": [x + 1 for x in c], "low": [x - 1 for x in c], "close": c,
                         "volume": [10.0] * n}, index=idx)


def test_upsert_load_across_months_and_overwrite(tmp_path):
    s = CandleStore(root=str(tmp_path))
    assert isinstance(s, ParquetCandleStore)
    t0 = datetime(2026, 11, 30, 23, 50, tzinfo=IST)  # crosses into December
    assert s.upsert("NIFTY08DEC2625650CE", "NFO", "1m", bars(t0, 20)) == 20
    assert sorted(p.stem for p in (tmp_path / "NFO" / "1m" / "NIFTY08DEC2625650CE").glob("*.parquet")) == \
        ["2026-11", "2026-12"]
    s.upsert("NIFTY08DEC2625650CE", "NFO", "1m", bars(t0 + timedelta(minutes=15), 10, base=500))  # overlap
    df = s.load("NIFTY08DEC2625650CE", "NFO", "1m", t0, t0 + timedelta(hours=1))
    assert len(df) == 25 and df["close"].iloc[15] == 500 and df.index.tz is not None
    assert s.last_ts("NIFTY08DEC2625650CE", "NFO", "1m") == t0 + timedelta(minutes=24)
    assert s.last_ts("NONE", "NFO", "1m") is None


def test_symbols_and_resample(tmp_path):
    s = CandleStore(root=str(tmp_path))
    t0 = datetime(2026, 12, 1, 9, 15, tzinfo=IST)
    for sym in ("CRUDEOIL18DEC26FUT", "CRUDEOIL19JAN27FUT", "GOLDM05JAN27FUT"):
        s.upsert(sym, "MCX", "1m", bars(t0, 30))
    assert s.symbols("MCX", "CRUDEOIL", "FUT") == ["CRUDEOIL18DEC26FUT", "CRUDEOIL19JAN27FUT"]
    five = s.load_or_resample("GOLDM05JAN27FUT", "MCX", "5m", t0, t0 + timedelta(hours=1))
    assert len(five) == 6 and five["high"].iloc[0] == 105



def test_stale_stored_interval_is_replaced_by_resampled_finer_bars(tmp_path):
    s = CandleStore(root=str(tmp_path))
    t0 = datetime(2026, 12, 1, 9, 15, tzinfo=IST)
    s.upsert("GOLDM05JAN27FUT", "MCX", "1m", bars(t0, 60))        # one hour of 1m
    s.upsert("GOLDM05JAN27FUT", "MCX", "15m", bars(t0, 2))        # an old partial 15m copy
    fifteen = s.load_or_resample("GOLDM05JAN27FUT", "MCX", "15m", t0, t0 + timedelta(hours=2))
    assert len(fifteen) == 4 and fifteen.index[-1] == t0 + timedelta(minutes=45)
    # A complete stored copy is used as is.
    s.upsert("SILVERM26FEB27FUT", "MCX", "1m", bars(t0, 60))
    full = bars(t0, 4, base=900)
    full.index = pd.DatetimeIndex([t0 + timedelta(minutes=15 * i) for i in range(4)])
    s.upsert("SILVERM26FEB27FUT", "MCX", "15m", full)
    again = s.load_or_resample("SILVERM26FEB27FUT", "MCX", "15m", t0, t0 + timedelta(hours=2))
    assert len(again) == 4 and again["close"].iloc[0] == 900

def test_old_chain_snapshots_move_to_parquet(clean_engine, tmp_path, monkeypatch):
    import json
    from sqlalchemy import text
    from orion.config.schema import RecorderConfig
    from orion.data.recorder import Recorder
    from orion.settings import get_settings

    monkeypatch.setenv("ORION_CANDLES_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        now = datetime(2026, 12, 2, 18, 0, tzinfo=IST)
        with clean_engine.begin() as c:
            for days in (40, 35, 1):
                c.execute(text("insert into chain_snapshots (taken_at, underlying, exchange, expiry, chain) "
                               "values (:t, 'NIFTY', 'NFO', '2026-12-08', cast(:c as jsonb))"),
                          {"t": now - timedelta(days=days), "c": json.dumps([{"strike": 25650}])})
        n = Recorder(None, clean_engine, RecorderConfig(chain_keep_days=30)).archive_chains(now)
        assert n == 2
        with clean_engine.connect() as c:
            assert c.execute(text("select count(*) from chain_snapshots")).scalar_one() == 1
        archived = pd.concat(pd.read_parquet(p) for p in (tmp_path / "_chains" / "NIFTY").glob("*.parquet"))
        assert len(archived) == 2 and json.loads(archived["chain"].iloc[0])[0]["strike"] == 25650
    finally:
        get_settings.cache_clear()
