"""MCX futures: contract resolution, charges, and a full replayed session in lots."""

from datetime import date, datetime, time, timedelta

import pandas as pd
import pytest

from orion.backtest.replay import run_session
from orion.config.defaults import futures_desk_template
from orion.config.schema import PaperBrokerConfig
from orion.data.candles import IST
from orion.firm.instruments import StaticExpiries, front_month, futures_symbol, resolve
from orion.firm.market import ReplayMarket
from orion.paper.charges import round_trip

from .helpers import SESSION, bars_from, snapshot

MCX = futures_desk_template()
DEC, JAN = date(2026, 12, 18), date(2027, 1, 19)


def at(hh, mm, day=SESSION):
    return datetime.combine(day, time(hh, mm), IST)


# ------------------------------------------------------------ resolution ---


def test_front_month_rolls_before_expiry():
    assert front_month([JAN, DEC], date(2026, 12, 2), 3) == DEC
    assert front_month([JAN, DEC], date(2026, 12, 15), 3) == DEC   # exactly 3 days out: still front
    assert front_month([JAN, DEC], date(2026, 12, 16), 3) == JAN   # 2 days out: rolled
    assert front_month([DEC], date(2026, 12, 17), 3) is None


def test_resolve_futures_and_refuse_without_spec():
    snap = snapshot(desk=MCX)
    t = resolve(snap, MCX, "CRUDEOIL", at(10, 0, date(2026, 12, 2)), StaticExpiries({"CRUDEOIL": [DEC, JAN]}))
    assert t.symbol == "CRUDEOIL18DEC26FUT" == futures_symbol("CRUDEOIL", DEC)
    assert t.multiplier == 100 and t.group == "energy" and t.instrument == "futures" and t.expiry == DEC
    assert resolve(snap, MCX, "COFFEE", at(10, 0), StaticExpiries({"COFFEE": [DEC]})) is None


# --------------------------------------------------------------- charges ---


def test_mcx_futures_charges_by_hand():
    # 2 lots of crude, 100 bbl each, 8000 -> 8040
    c = round_trip(PaperBrokerConfig(), side="BUY", qty=2, entry=8000, exit=8040, multiplier=100, instrument="futures")
    buy, sell = 2 * 100 * 8000, 2 * 100 * 8040
    brokerage = 40.0  # ₹20 cap per order
    ctt = sell * 0.01 / 100
    exch = (buy + sell) * 0.0021 / 100
    sebi = (buy + sell) * 0.0001 / 100
    stamp = buy * 0.002 / 100
    gst = (brokerage + exch + sebi) * 0.18
    assert c.stt == pytest.approx(ctt, abs=0.01) and c.total == pytest.approx(brokerage + ctt + exch + sebi + stamp + gst, abs=0.05)


# ---------------------------------------------------------------- replay ---


def crude_session(target_hit: bool) -> pd.DataFrame:
    """Quiet warm-up days at 8000, then a morning range and a breakout at 09:15 (range 09:00-09:15)."""
    rows = []
    d = SESSION
    days = []
    while len(days) < 4:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            days.append(d)
    for day in reversed(days):
        t = at(9, 0, day)
        for i in range(160):
            up = 6 * (0.6 + 0.4 * ((i * 7) % 5) / 4)
            dn = 6 * (0.6 + 0.4 * ((i * 3) % 5) / 4)
            rows.append((t, 8000, 8000 + up, 8000 - dn, 8000 + (2 if i % 2 else -2), 300))
            t += timedelta(minutes=5)
    rows += [
        (at(9, 0), 8002, 8020, 7998, 8012, 600),
        (at(9, 5), 8012, 8018, 8004, 8010, 500),
        (at(9, 10), 8010, 8016, 8000, 8014, 500),
        (at(9, 15), 8014, 8034, 8012, 8030, 3000),  # close above range high 8020 + buffer
    ]
    t, p = at(9, 20), 8031.0
    for i in range(170):
        spike = 60 if (target_hit and i == 20) else 4
        rows.append((t, p, p + spike, p - 3, p + 1, 400))
        t += timedelta(minutes=5)
    return bars_from(rows)


def run(target_hit=True, **snap_kw):
    desk = MCX.model_copy(update={"watchlist": ["CRUDEOIL"], "setups": ["orb"]})
    snap = snapshot(desk=desk, scoring={"score_threshold": 50, "strict_threshold": 50}, **snap_kw)
    sym = "CRUDEOIL18DEC26FUT"
    market = ReplayMarket({(sym, "5m"): crude_session(target_hit)}, "5m")
    return run_session(snap, "test-desk", SESSION, market, expiries=StaticExpiries({"CRUDEOIL": [DEC, JAN]}))


def test_crude_orb_trades_in_lots_and_pnl_uses_the_multiplier():
    report, ledger = run()
    assert report.filled == 1
    d = next(iter(ledger.decisions.values()))
    assert d["instrument"] == "futures" and d["underlying"] == "CRUDEOIL" and d["multiplier"] == 100
    assert d["symbol"] == "CRUDEOIL18DEC26FUT" and "contract/crudeoil" in d["config_versions"]
    p = next(iter(ledger.positions.values()))
    assert p.opened_at == at(9, 20) and p.exit_reason == "target"
    gross = round((p.exit_price - p.entry_price) * p.qty * 100, 2)
    charges = round_trip(snapshot().paper, side="BUY", qty=p.qty, entry=p.entry_price, exit=p.exit_price,
                         multiplier=100, instrument="futures").total
    assert p.gross_pnl == gross and p.charges == charges and p.net_pnl == round(gross - charges, 2)
    # risk per lot = (entry - stop) x 100; 0.5% of the desk's 10L allows floor(5000 / that)
    assert p.qty == min(int(5000 // ((d["entry"] - d["stop"]) * 100)), 5, int(1_500_000 // (d["entry"] * 100)))


def test_mcx_position_squares_off_at_the_desk_time_not_1515():
    _, ledger = run(target_hit=False)
    p = next(iter(ledger.positions.values()))
    assert p.exit_reason == "square_off" and p.closed_at == at(23, 15)


def test_agent_reduce_on_a_single_lot_is_a_labelled_reject_not_a_gate_block():
    from orion.firm.review import Reviewer
    from orion.llm.gateway import FakeAdapter, Gateway

    answer = {"action": "reduce", "size_multiplier": 0.5, "confidence": 0.5, "reasons": ["late in move"], "risks": []}
    gateway = Gateway({"anthropic": FakeAdapter(lambda m, s, u: answer)})
    desk = MCX.model_copy(update={"watchlist": ["CRUDEOIL"], "setups": ["orb"], "analyst_agent": "commodities-analyst"})
    snap = snapshot(desk=desk, scoring={"score_threshold": 50, "strict_threshold": 50, "cio_grey_zone": 0},
                    risk={"futures_max_lots": 1})
    market = ReplayMarket({("CRUDEOIL18DEC26FUT", "5m"): crude_session(True)}, "5m")
    report, ledger = run_session(snap, "test-desk", SESSION, market, lambda lg: Reviewer(gateway, lg),
                                 StaticExpiries({"CRUDEOIL": [DEC, JAN]}))
    d = next(iter(ledger.decisions.values()))
    assert report.vetoed == 1 and report.blocked == 0 and d.get("gate") is None
    step = d["review"]["steps"][-1]
    assert step["outcome"] == "reject" and "treated as reject" in step["note"]  # not a silent rounding veto


def test_desk_overrides_change_only_that_desks_setup():
    from orion.firm.intraday import desk_setup
    snap = snapshot(desk=MCX)
    desk = MCX.model_copy(update={"stop_atr": 1.0, "target_r": 3.0})
    ema = desk_setup(snap.setups["ema_pullback"], "ema_pullback", desk)
    orb = desk_setup(snap.setups["orb"], "orb", desk)
    assert (ema.stop_atr, ema.target_r, orb.max_stop_atr, orb.target_r) == (1.0, 3.0, 1.0, 3.0)
    assert snap.setups["ema_pullback"].stop_atr == 1.5  # the shared setup is untouched
    assert desk_setup(snap.setups["ema_pullback"], "ema_pullback", MCX) is snap.setups["ema_pullback"]
