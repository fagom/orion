"""Index options (buy-only): contract picking, premium levels, sizing, charges, and replayed sessions."""

from datetime import date, datetime, time, timedelta

import pandas as pd
import pytest
from sqlalchemy import text

from orion.backtest.replay import run_session
from orion.config.defaults import default_desks
from orion.config.schema import PaperBrokerConfig
from orion.config.snapshot import Session
from orion.data.candles import IST
from orion.firm.instruments import (
    OptionContract,
    RecordedOptionPicker,
    StaticOptionPicker,
    offset_steps,
    pick_expiry,
)
from orion.firm.market import ReplayMarket
from orion.paper.charges import round_trip
from orion.risk.gate import BookState, ProposedTrade, evaluate

from .helpers import SESSION, at, bars_from, snapshot
from .test_quant import orb_session

DESK = default_desks()["index-options"]
TUE, NEXT_TUE = date(2026, 12, 1), date(2026, 12, 8)


# ------------------------------------------------------------- picking ---


def test_expiry_day_is_skipped_by_default():
    assert pick_expiry([TUE, NEXT_TUE], TUE, 1) == NEXT_TUE   # expiry day: next week's contract
    assert pick_expiry([TUE, NEXT_TUE], TUE, 0) == TUE        # allowed when set to 0
    assert pick_expiry([TUE, NEXT_TUE], date(2026, 11, 30), 1) == TUE


def test_strike_offsets_for_calls_and_puts():
    assert offset_steps("ITM1", "CE") == -1 and offset_steps("OTM1", "CE") == 1
    assert offset_steps("ITM1", "PE") == 1 and offset_steps("OTM2", "PE") == -2
    assert offset_steps("ATM", "PE") == 0


@pytest.mark.db
def test_recorded_picker_finds_atm_and_offsets(clean_engine):
    rows = [{"s": f"NIFTY08DEC26{k}{t}", "ts": at(9, 15)} for k in range(25800, 26001, 50) for t in ("CE", "PE")]
    rows += [{"s": "NIFTY01DEC2625900CE", "ts": at(9, 15)}]
    with clean_engine.begin() as c:
        c.execute(text("insert into candles (symbol, exchange, interval, ts, open, high, low, close, volume) "
                       "values (:s, 'NFO', '5m', :ts, 1, 1, 1, 1, 0)"), rows)
    picker = RecordedOptionPicker(clean_engine, {"NIFTY": 65})
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)  # Tuesday: the 01DEC contract expires today -> skipped
    atm = picker.pick("NIFTY", "BUY", 25893.25, now, DESK)
    assert atm.symbol == "NIFTY08DEC2625900CE" and atm.lot_size == 65 and atm.delta == 0.5
    otm_put = picker.pick("NIFTY", "SELL", 25893.25, now, DESK.model_copy(update={"option_offset": "OTM1"}))
    assert otm_put.symbol == "NIFTY08DEC2625850PE" and otm_put.delta == 0.4
    assert picker.pick("NIFTY", "BUY", 30_000, now, DESK.model_copy(update={"option_offset": "OTM2"})) is None


# ------------------------------------------------------- charges & gate ---


def test_option_buyer_charges_by_hand():
    # 2 lots x 65 of a 120 -> 150 premium
    c = round_trip(PaperBrokerConfig(), side="BUY", qty=2, entry=120, exit=150, multiplier=65, instrument="options")
    buy, sell = 2 * 65 * 120, 2 * 65 * 150
    brokerage = 20 + 20  # flat ₹20 per executed option order
    stt = sell * 0.1 / 100
    exch = (buy + sell) * 0.03503 / 100
    sebi = (buy + sell) * 0.0001 / 100
    stamp = buy * 0.003 / 100
    gst = (brokerage + exch + sebi) * 0.18
    assert c.stt == pytest.approx(stt, abs=0.01)
    assert c.total == pytest.approx(brokerage + stt + exch + sebi + stamp + gst, abs=0.05)


def test_gate_caps_premium_and_lots():
    snap = snapshot()
    ses = Session("09:15", "15:30", "14:30", "15:15")
    book = BookState(500_000, [], 0, 0, None)
    trade = ProposedTrade("NIFTY08DEC2625900CE", "BUY", 50, 120.0, 100.0, 65.0, "options", "options:NIFTY")
    r = evaluate(trade, book, snap.risk, snap.firm, ses, at(10, 30))
    # risk: 5L x 0.5% / (20 x 65) = 1 lot ; premium cap 10% of 5L / (120 x 65) = 6 ; max lots 10
    assert r.action == "reduce" and r.qty == 1
    cheap_stop = ProposedTrade("NIFTY08DEC2625900CE", "BUY", 50, 120.0, 118.0, 65.0, "options", "options:NIFTY")
    assert evaluate(cheap_stop, book, snap.risk, snap.firm, ses, at(10, 30)).qty == 6  # premium cap binds
    assert evaluate(trade, book, snap.risk, snap.firm, ses, at(14, 45)).checks["time_window"] is False


# ------------------------------------------------------------- replay ---

CALL = OptionContract("NIFTY08DEC2625900CE", "NFO", "NIFTY", NEXT_TUE, 25900, "CE", 65, 0.5)
PUT = OptionContract("NIFTY08DEC2625900PE", "NFO", "NIFTY", NEXT_TUE, 25900, "PE", 65, 0.5)


def option_bars(start_premium: float, jump_at: int | None, jump: float) -> pd.DataFrame:
    rows, t, p = [], at(9, 35), start_premium
    for i in range(70):
        hi = p + (jump if i == jump_at else 1)
        rows.append((t, p, hi, p - 1, p + 0.2, 500))
        t += timedelta(minutes=5)
    return bars_from(rows)


SCALE = 50  # synthetic index around 5,000 so stop distances in index points are realistic for a premium


def scaled(bars: pd.DataFrame) -> pd.DataFrame:
    out = bars.copy()
    out[["open", "high", "low", "close"]] *= SCALE
    return out


def run(contract, opt_bars, index_bars=None, desk_update=None, **snap_kw):
    desk = DESK.model_copy(update={"watchlist": ["NIFTY"], "setups": ["orb"], "timeframe": "5m",
                                   "capital_inr": 1_000_000, **(desk_update or {})})
    snap = snapshot(desk=desk, scoring={"score_threshold": 50, "strict_threshold": 50}, **snap_kw)
    market = ReplayMarket({("NIFTY", "5m"): scaled(index_bars if index_bars is not None else orb_session()),
                           (contract.symbol, "5m"): opt_bars}, "5m")
    return snap, *run_session(snap, "test-desk", SESSION, market, option_picker=StaticOptionPicker(contract))


def test_long_signal_buys_a_call_and_premium_levels_use_delta():
    snap, report, ledger = run(CALL, option_bars(120, jump_at=4, jump=120))
    assert report.filled == 1
    d = next(iter(ledger.decisions.values()))
    f = d["features"]
    assert d["instrument"] == "options" and d["side"] == "BUY" and d["symbol"] == CALL.symbol
    assert d["underlying"] == "NIFTY" and d["multiplier"] == 65 and f["index_side"] == "BUY"
    entry = round(120 * 1.005, 2)                          # next open + 0.5% half-spread
    assert d["entry"] == entry
    expected_stop = max(entry - 0.5 * (f["index_entry"] - f["index_stop"]), entry * 0.6)
    assert d["stop"] == pytest.approx(expected_stop, abs=0.01)
    assert d["target"] == pytest.approx(entry + 0.5 * (f["index_target"] - f["index_entry"]), abs=0.01)
    p = next(iter(ledger.positions.values()))
    assert p.exit_reason == "target" and p.entry_price == entry
    assert p.exit_price == round(d["target"] * (1 - 3 / 10_000 - 0.005), 2)  # sold at the bid
    gross = round((p.exit_price - p.entry_price) * p.qty * 65, 2)
    charges = round_trip(snap.paper, side="BUY", qty=p.qty, entry=p.entry_price, exit=p.exit_price,
                         multiplier=65, instrument="options").total
    assert p.gross_pnl == gross and p.net_pnl == round(gross - charges, 2)


def test_short_signal_buys_a_put():
    idx = orb_session(breakout_close=99.0)  # close below the opening range low (100.0)
    idx.loc[at(9, 30), "low"] = 98.5
    _, report, ledger = run(PUT, option_bars(110, jump_at=None, jump=0), index_bars=idx)
    d = next(iter(ledger.decisions.values()))
    assert d["symbol"] == PUT.symbol and d["side"] == "BUY" and d["features"]["index_side"] == "SELL"
    p = next(iter(ledger.positions.values()))
    assert p.exit_reason == "square_off" and p.closed_at == at(15, 15)


def test_premium_stop_cap_limits_the_loss():
    _, _, ledger = run(CALL, option_bars(120, jump_at=None, jump=0),
                       desk_update={"option_max_premium_loss_pct": 10})
    d = next(iter(ledger.decisions.values()))
    delta_stop = d["entry"] - 0.5 * (d["features"]["index_entry"] - d["features"]["index_stop"])
    assert delta_stop < d["entry"] * 0.9  # the delta-converted stop would allow more than 10%...
    assert d["stop"] == pytest.approx(d["entry"] * 0.9, abs=0.01)  # ...so the cap sets it


def test_a_candidate_without_an_option_price_is_skipped_not_fatal():
    snap, report, ledger = run(CALL, option_bars(120, jump_at=None, jump=0).iloc[0:0])  # no option bars at all
    assert report.filled == 0 and not ledger.positions
