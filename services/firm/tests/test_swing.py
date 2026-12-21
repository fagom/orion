"""Post-results desk: signal detection on synthetic bhavcopies, nightly scan, next-open fills, timed exits."""

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

from orion.config.schema import PaperBrokerConfig, SwingConfig
from orion.data.candles import IST
from orion.swing.desk import SwingDesk, add_sessions, option_symbol
from orion.swing.signals import atm_rows, b76_straddle, find_signals, implied_vol

EXP = date(2026, 3, 26)


def sessions(n: int, end: date = date(2026, 2, 20)) -> list[date]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def bhav_day(d: date, stocks: dict[str, tuple[float, float, float]]) -> pd.DataFrame:
    """stocks: sym -> (future, iv, volume). ATM strike 100-step grid, CE/PE priced by Black-76 at that IV."""
    rows = []
    T = (EXP - d).days / 365
    for sym, (F, iv, vol) in stocks.items():
        rows.append({"date": d, "sym": sym, "inst": "FUT", "idx": False, "expiry": EXP, "strike": 0.0, "cp": "", "open": F, "high": F,
                         "low": F, "close": F, "settle": F, "oi": 1, "doi": 0, "vol": vol, "lot": 500.0})
        for k in (round(F / 100) * 100 - 100, round(F / 100) * 100, round(F / 100) * 100 + 100):
            strad = float(b76_straddle(F, k, T, iv))
            ce = max(F - k, 0) + (strad - abs(F - k)) / 2
            pe = ce - (F - k)
            for cp, px in (("CE", ce), ("PE", pe)):
                rows.append({"date": d, "sym": sym, "inst": "OPT", "idx": False, "expiry": EXP, "strike": float(k), "cp": cp,
                                 "open": px, "high": px, "low": px, "close": px, "settle": px, "oi": 1, "doi": 0, "vol": vol, "lot": 500.0})
    return pd.DataFrame(rows)


def history(n: int = 90, crush_on_last: bool = True, move: float = 0.05):
    """A quiet stock (AAA) and a liquid control (BBB); AAA's IV crushes and its price jumps on the last day."""
    rng = np.random.default_rng(3)
    days = sessions(n)
    out, F = [], 2000.0
    for i, d in enumerate(days):
        last = i == n - 1
        F = F * (1 + (move if last and crush_on_last else rng.normal(0, 0.01)))
        iv = 0.25 if (last and crush_on_last) else 0.40
        out.append(bhav_day(d, {"AAA": (F, iv, 1000), "BBB": (1500.0, 0.30, 2000)}))
    return days, out


def test_implied_vol_round_trip():
    p = b76_straddle(1000, 1000, 30 / 365, 0.35)
    assert float(implied_vol(np.array([p]), np.array([1000]), np.array([1000]), np.array([30 / 365]))[0]) \
        == pytest.approx(0.35, abs=1e-4)


def test_find_signal_on_crush_with_big_move():
    _days, raw = history()
    hist = [atm_rows(x) for x in raw]
    sigs = find_signals(hist, liquidity_top=10)
    assert [s.symbol for s in sigs] == ["AAA"]
    s = sigs[0]
    assert s.side == "CE" and s.z > 1 and s.expiry == EXP and s.iv_after < s.iv_before * 0.85
    assert s.lot == 500


def test_no_signal_without_crush_small_move_or_illiquid():
    _, raw = history(crush_on_last=False)
    assert find_signals([atm_rows(x) for x in raw], liquidity_top=10) == []
    _, raw = history(move=0.002)        # crush but the price barely moved
    assert find_signals([atm_rows(x) for x in raw], liquidity_top=10) == []
    _, raw = history()
    assert find_signals([atm_rows(x) for x in raw], liquidity_top=1) == []   # AAA ranks 2nd on volume


def test_down_move_buys_put_and_calls_only_skips_it():
    _, raw = history(move=-0.05)
    hist = [atm_rows(x) for x in raw]
    assert find_signals(hist, liquidity_top=10)[0].side == "PE"
    assert find_signals(hist, liquidity_top=10, calls_only=True) == []


def test_option_symbol_and_sessions():
    assert option_symbol("TCS", date(2026, 3, 26), 4100.0, "CE") == "TCS26MAR264100CE"
    assert option_symbol("ITC", date(2026, 3, 26), 412.5, "PE") == "ITC26MAR26412.5PE"
    assert add_sessions(date(2026, 2, 20), 4, lambda d: d.weekday() < 5) == date(2026, 2, 26)


class FakeStore:
    def __init__(self, days, raw, publish=True):
        self.frames = dict(zip(days, raw))
        self.publish = publish

    def fetch(self, d):
        return self.publish and d in self.frames

    def backfill(self, end, sessions):
        return 0

    def days(self):
        return sorted(self.frames)

    def atm(self, d, min_dte):
        return atm_rows(self.frames[d], min_dte)


@pytest.fixture
def desk_and_signal(clean_engine):
    days, raw = history()
    desk = SwingDesk(clean_engine, FakeStore(days, raw))
    res = desk.scan(SwingConfig(liquidity_top=10), days[-1])
    assert res.status == "succeeded" and res.signals == 1
    return desk, days[-1], clean_engine


def test_scan_saves_signal_and_is_idempotent(desk_and_signal):
    desk, d, eng = desk_and_signal
    assert desk.scan(SwingConfig(liquidity_top=10), d).note == "already scanned"
    with eng.connect() as c:
        s = c.execute(text("select * from sw_signals")).mappings().one()
    assert s["symbol"] == "AAA" and s["status"] == "pending" and s["option_symbol"].startswith("AAA26MAR26")


def test_scan_without_file_is_no_data(clean_engine):
    days, raw = history()
    desk = SwingDesk(clean_engine, FakeStore(days, raw, publish=False))
    assert desk.scan(SwingConfig(), days[-1]).status == "no_data"
    assert not desk.scanned(days[-1])


def test_fill_then_exit_after_hold(desk_and_signal):
    desk, d, eng = desk_and_signal
    with eng.connect() as c:
        ref = float(c.execute(text("select ref_price from sw_signals")).scalar_one())
    cfg = SwingConfig(stake_inr=10 * ref * 500)
    morning = datetime.combine(d + timedelta(days=3), datetime.min.time(), IST).replace(hour=9, minute=20)  # Monday
    opened = desk.fill(cfg, morning, lambda s: {"ltp": ref, "ask": ref * 1.01, "bid": ref * 0.99})
    assert opened == 1
    with eng.connect() as c:
        p = c.execute(text("select * from sw_positions")).mappings().one()
        sig = c.execute(text("select status from sw_signals")).scalar_one()
    assert sig == "filled" and p["lots"] >= 1 and p["qty"] == p["lots"] * 500
    assert float(p["entry_price"]) == pytest.approx(ref * 1.01, abs=0.01)
    assert p["exit_due"] == date(2026, 2, 27)                     # 5 sessions including the entry day
    paper = PaperBrokerConfig()
    early = morning.replace(day=24, hour=15, minute=20)
    assert desk.exit_due(cfg, paper, early, lambda s: {"ltp": ref * 2}) == 0
    late = morning.replace(day=27, hour=15, minute=20)
    assert desk.exit_due(cfg, paper, late, lambda s: {"ltp": ref * 2, "bid": ref * 1.98}) == 1
    with eng.connect() as c:
        p = c.execute(text("select * from sw_positions")).mappings().one()
    assert p["status"] == "closed" and float(p["net_pnl"]) > 0 and float(p["charges"]) > 0
    book = desk.book(cfg)
    assert book["trades"] == 1 and book["wins"] == 1 and book["cash"] == pytest.approx(cfg.capital_inr + book["realised"])


def test_fill_skips_when_lot_too_dear_or_price_ran(desk_and_signal):
    desk, d, eng = desk_and_signal
    with eng.connect() as c:
        ref = float(c.execute(text("select ref_price from sw_signals")).scalar_one())
    morning = datetime.combine(d + timedelta(days=3), datetime.min.time(), IST).replace(hour=9, minute=20)
    assert desk.fill(SwingConfig(stake_inr=1_000), morning, lambda s: {"ltp": ref}) == 0
    with eng.connect() as c:
        s = c.execute(text("select status, status_reason from sw_signals")).mappings().one()
    assert s["status"] == "skipped" and "one lot costs" in s["status_reason"]


def test_missing_quote_retries_then_skips(desk_and_signal):
    desk, d, eng = desk_and_signal
    morning = datetime.combine(d + timedelta(days=3), datetime.min.time(), IST).replace(hour=9, minute=20)
    assert desk.fill(SwingConfig(), morning, lambda s: None) == 0
    with eng.connect() as c:
        assert c.execute(text("select status from sw_signals")).scalar_one() == "pending"
    assert desk.fill(SwingConfig(), morning + timedelta(minutes=45), lambda s: None) == 0
    with eng.connect() as c:
        assert c.execute(text("select status from sw_signals")).scalar_one() == "skipped"


def test_stale_signal_expires(desk_and_signal):
    desk, d, eng = desk_and_signal
    later = datetime.combine(d + timedelta(days=4), datetime.min.time(), IST).replace(hour=9, minute=20)  # Tuesday
    assert desk.fill(SwingConfig(), later, lambda s: {"ltp": 1.0}) == 0
    with eng.connect() as c:
        assert c.execute(text("select status from sw_signals")).scalar_one() == "expired"


def test_api_book_signals_runs(desk_and_signal):
    from fastapi.testclient import TestClient

    from orion.api.app import create_app

    _, _, eng = desk_and_signal
    with TestClient(create_app(eng, run_firm=False)) as c:
        book = c.get("/api/swing/book")
        sigs = c.get("/api/swing/signals")
        runs = c.get("/api/swing/runs")
        scan = c.post("/api/swing/scan")
    assert book.status_code == 200 and book.json()["capital"] == 100_000 and book.json()["open"] == []
    assert [s["symbol"] for s in sigs.json()] == ["AAA"]
    assert runs.json()[0]["status"] == "succeeded"
    assert scan.status_code == 409          # no embedded runner in tests
