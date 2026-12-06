"""DbLedger against Postgres: the same replay as test_replay, persisted, plus live dedupe."""

import pytest
from sqlalchemy import text

from orion.backtest.replay import run_session
from orion.firm.intraday import IntradayEngine
from orion.firm.ledger import AgentRunRow, DbLedger, MemoryLedger
from orion.firm.market import ReplayMarket

from .helpers import SESSION, at, snapshot
from .test_replay import DESK, LOOSE, session_bars

pytestmark = pytest.mark.db


def test_db_ledger_matches_memory_ledger(clean_engine):
    snap = snapshot(desk=DESK, scoring=LOOSE)
    mem_report, mem = run_session(snap, "test-desk", SESSION, ReplayMarket({("TEST", "5m"): session_bars()}, "5m"))

    ledger = DbLedger(clean_engine, mode="replay")
    engine = IntradayEngine(ledger, ReplayMarket({("TEST", "5m"): session_bars()}, "5m"))
    t = at(9, 20)
    while t <= at(15, 30):
        engine.monitor(snap, t)
        if t < at(15, 15):
            engine.scan(snap, "test-desk", t)
        t = t.__class__.fromtimestamp(t.timestamp() + 300, t.tzinfo)

    with clean_engine.connect() as c:
        pos = c.execute(text("select qty, entry_price, exit_price, exit_reason, net_pnl from positions")).one()
        dec = c.execute(text("select status, config_versions, final_qty from decisions")).one()
        scans = c.execute(text("select count(*) from scan_runs where finished_at is not null")).scalar_one()
    m = next(iter(mem.positions.values()))
    assert (pos.qty, float(pos.entry_price), float(pos.exit_price), pos.exit_reason) == \
        (m.qty, m.entry_price, m.exit_price, m.exit_reason)
    assert float(pos.net_pnl) == pytest.approx(mem_report.net)
    assert dec.status == "filled" and dec.final_qty == m.qty and dec.config_versions["setup_orb/default"] == 1
    assert scans > 60


def test_live_decisions_are_deduplicated_per_session(clean_engine):
    ledger = DbLedger(clean_engine, mode="live")
    rec = {"session_date": SESSION, "desk_key": "d", "symbol": "INFY", "exchange": "NSE", "side": "BUY",
           "setup": "orb", "bar_ts": at(9, 30), "score": 70, "entry": 100, "stop": 99, "target": 102,
           "proposed_qty": 10, "status": "reviewing", "config_versions": {"risk/default": 1}}
    assert ledger.insert_decision(rec) is not None
    assert ledger.insert_decision(rec) is None
    assert DbLedger(clean_engine, mode="replay").insert_decision(rec) is not None  # replays are not deduped


def test_month_spend_sums_agent_runs(clean_engine):
    ledger = DbLedger(clean_engine)
    for cost in (0.01, 0.02):
        ledger.save_agent_run(AgentRunRow(id=__import__("uuid").uuid4().__str__(), decision_id=None,
                                          agent_key="cio", agent_version=1, role="cio", purpose="review",
                                          status="succeeded", cost_usd=cost))
    assert ledger.month_spend(at(0, 0).replace(day=1)) == pytest.approx(0.03)
    assert ledger.month_spend(at(0, 0).replace(day=1), "journal") == 0


def test_partial_exit_and_exit_state_persist(clean_engine):
    from orion.firm.ledger import PositionRow

    ledger = DbLedger(clean_engine, mode="live")
    t = at(10, 0)
    with clean_engine.begin() as c:
        dec = c.execute(text(
            "insert into decisions (mode, session_date, desk_key, symbol, exchange, side, setup, bar_ts, score, "
            "entry, stop, target, proposed_qty, status) values ('live', :d, 'opt', 'OPT', 'NFO', 'BUY', 'fvg', :t, "
            "70, 100, 90, 130, 4, 'filled') returning id"), {"d": SESSION, "t": t}).scalar_one()
    pid = ledger.open_position(PositionRow(id="7b1f6d44-0c55-4e8e-9d0a-2f7b8a1c0001", desk_key="opt",
                                           decision_id=str(dec), symbol="OPT", exchange="NFO", side="BUY", qty=4,
                                           entry_price=100, stop=90, target=130, opened_at=t, instrument="options",
                                           multiplier=65))
    ledger.update_exit_state(pid, stop=100, best_price=112, partial_done=False)
    ledger.book_partial(pid, 2, closed_at=at(10, 5), exit_price=110, exit_reason="partial", gross_pnl=1300,
                        charges=60, net_pnl=1240)
    [p] = ledger.open_positions()
    assert p.qty == 2 and p.stop == 100 and p.best_price == 112 and p.initial_stop == 90 and p.partial_done
    with clean_engine.connect() as c:
        part = c.execute(text("select qty, exit_reason, net_pnl, decision_id from positions where closed_at is not null")).one()
    assert part.qty == 2 and part.exit_reason == "partial" and float(part.net_pnl) == 1240 and str(part.decision_id) == str(dec)
    book = ledger.book_state(SESSION, 1_000_000, "opt")
    assert book.trades_today == 1 and book.realized_pnl_today == 1240
    assert book.losses_today == 0  # the trade is still open: a booked partial is not a closed trade

    # The rest stops out for more than the partial made: one losing trade, counted once.
    ledger.close_position(pid, closed_at=at(10, 30), exit_price=88, exit_reason="stop", gross_pnl=-1560,
                          charges=60, net_pnl=-1620)
    assert ledger.book_state(SESSION, 1_000_000, "opt").losses_today == 1
    assert ledger.book_state(SESSION, 1_000_000, "other-desk").losses_today == 0
