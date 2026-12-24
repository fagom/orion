import json
import time
from datetime import date, datetime

import pandas as pd
import pytest

from orion.api.charts import build_interval, load_page
from orion.data.candles import IST, empty_bars


def minute_bars(day: date, start="09:15", n=375, step=1) -> pd.DataFrame:
    t0 = pd.Timestamp(f"{day} {start}", tz=IST)
    idx = pd.DatetimeIndex([t0 + pd.Timedelta(minutes=i * step) for i in range(n)], name="ts")
    close = pd.Series(range(n), index=idx, dtype=float) + 100
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 10.0})


def daily_bars(days: list[date]) -> pd.DataFrame:
    idx = pd.DatetimeIndex([pd.Timestamp(d, tz=IST) for d in days], name="ts")
    v = pd.Series(range(len(days)), index=idx, dtype=float) + 100
    return pd.DataFrame({"open": v, "high": v + 5, "low": v - 5, "close": v + 1, "volume": 1.0})


def test_3m_bars_anchor_at_session_open():
    out = build_interval(minute_bars(date(2026, 12, 23)), "3m", "NSE")
    assert out.index[0] == pd.Timestamp("2026-12-23 09:15", tz=IST)
    assert out.index[1] == pd.Timestamp("2026-12-23 09:18", tz=IST)
    first = out.iloc[0]
    assert (first.open, first.close, first.high, first.low, first.volume) == (100, 102, 103, 99, 30)


def test_4h_bars_for_mcx_start_at_nine():
    out = build_interval(minute_bars(date(2026, 12, 23), start="09:00", n=14 * 60, step=1).resample("1h").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}), "4h", "MCX")
    assert [t.strftime("%H:%M") for t in out.index] == ["09:00", "13:00", "17:00", "21:00"]


def test_weekly_and_monthly_bars_from_daily():
    days = [date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 4), date(2026, 12, 7)]
    d = daily_bars(days)
    w = build_interval(d, "W", "NSE")
    assert list(w.index.date) == [date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 7)]
    assert w.iloc[1].open == 101 and w.iloc[1].close == 104 and w.iloc[1].high == 108
    m = build_interval(d, "M", "NSE")
    assert list(m.index.date) == [date(2026, 11, 27), date(2026, 12, 1)]
    assert m.iloc[0].close == 102 and m.iloc[1].volume == 3


class FakeClient:
    def __init__(self, bars: pd.DataFrame):
        self.bars = bars
        self.calls = []

    def history(self, symbol, exchange, interval, start, end):
        self.calls.append((interval, start, end))
        b = self.bars
        sel = b[(b.index.date >= date.fromisoformat(start)) & (b.index.date <= date.fromisoformat(end))]
        return [{"timestamp": int(ts.timestamp()), **r} for ts, r in sel.iterrows()]


def test_older_pages_stop_before_the_oldest_bar_and_end_when_history_runs_out(monkeypatch):
    monkeypatch.setattr("orion.api.charts._recorded_bars", lambda *a, **k: empty_bars())
    bars = pd.concat([minute_bars(date(2026, 12, d), step=5, n=75) for d in (21, 22, 23)])
    client = FakeClient(bars)
    now = datetime(2026, 12, 23, 16, 0, tzinfo=IST)
    page, more, _ = load_page(None, client, "NIFTY", "NSE_INDEX", "5m", None, now)
    assert len(page) == 225 and more
    before = pd.Timestamp("2026-12-22 09:15", tz=IST).to_pydatetime()
    older, more, _ = load_page(None, client, "NIFTY", "NSE_INDEX", "5m", before, now)
    assert older.index.max() < before and set(older.index.date) == {date(2026, 12, 21)}
    oldest = pd.Timestamp("2026-12-21 09:15", tz=IST).to_pydatetime()
    none, more, _ = load_page(None, client, "NIFTY", "NSE_INDEX", "5m", oldest, now)
    assert none.empty and not more
    assert all(c[0] == "5m" for c in client.calls)


def test_stream_socket_pushes_ticks_for_its_symbol_only(clean_engine):
    from fastapi.testclient import TestClient

    from orion.api.app import create_app
    from orion.data.quote_stream import QuoteStream

    qs = QuoteStream("ws://unused", "key")
    qs._connected = True
    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        c.app.state.runner = type("R", (), {"quotes": qs, "stop": lambda self: None})()
        with c.websocket_connect("/api/chart/stream?symbol=nifty&exchange=NSE_INDEX") as ws:
            assert ws.receive_json() == {"type": "hello", "connected": True}
            assert qs._views == {("NIFTY", "NSE_INDEX"): 1}
            qs.handle(json.dumps({"type": "market_data", "symbol": "BANKNIFTY", "exchange": "NSE_INDEX",
                                  "data": {"ltp": 50000}}))
            qs.handle(json.dumps({"type": "market_data", "symbol": "NIFTY", "exchange": "NSE_INDEX",
                                  "data": {"ltp": 26001.5, "volume": 10, "timestamp": 1}}))
            assert ws.receive_json() == {"type": "tick", "ltp": 26001.5, "volume": 10.0, "at": 1}
        for _ in range(50):
            if not qs._views:
                break
            time.sleep(0.02)
        assert qs._views == {} and qs._listeners == []


def test_stream_socket_closes_without_a_live_stream(clean_engine):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from orion.api.app import create_app

    with (TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c,
          c.websocket_connect("/api/chart/stream?symbol=NIFTY&exchange=NSE_INDEX") as ws):
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4503


def test_crypto_goes_to_the_crypto_instance_and_skips_the_indian_stream(clean_engine):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from orion.api.app import create_app
    from orion.api.charts import client_for, session_open
    from orion.data.quote_stream import QuoteStream
    from orion.settings import get_settings

    with client_for("CRYPTO") as c:
        assert c.host == get_settings().crypto_openalgo_host.rstrip("/")
    with client_for("NSE") as c:
        assert c.host == get_settings().openalgo_host.rstrip("/")
    assert session_open("CRYPTO") == "05:30"
    qs = QuoteStream("ws://unused", "key")
    qs._connected = True
    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        c.app.state.runner = type("R", (), {"quotes": qs, "stop": lambda self: None})()
        with c.websocket_connect("/api/chart/stream?symbol=BTCUSDFUT&exchange=CRYPTO") as ws:
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_json()
            assert e.value.code == 4503
        assert qs._views == {}
