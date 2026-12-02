"""End-to-end replay of a synthetic session through the full pipeline."""

import pandas as pd
import pytest

from orion.backtest.replay import run_session
from orion.config.defaults import default_desks
from orion.firm.market import ReplayMarket
from orion.firm.review import Reviewer
from orion.llm.gateway import FakeAdapter, Gateway
from orion.paper.charges import round_trip

from .helpers import SESSION, at, bars_from, snapshot
from .test_quant import orb_session

DESK = default_desks()["largecap-intraday"].model_copy(update={"watchlist": ["TEST"], "setups": ["orb"]})
LOOSE = {"score_threshold": 50, "strict_threshold": 50}


def session_bars(target_hit: bool = True) -> pd.DataFrame:
    bars = orb_session()
    after = []
    t, p = at(9, 35), 101.6
    for i in range(70):
        hi = p + (2.8 if (target_hit and i == 4) else 0.3)
        after.append((t, p, hi, p - 0.2, p + 0.1, 1200))
        t += pd.Timedelta(minutes=5)
    return pd.concat([bars, bars_from(after)])


def market(bars):
    return ReplayMarket({("TEST", "5m"): bars}, "5m")


def test_orb_trade_hits_target_and_pnl_matches_hand_calculation():
    snap = snapshot(desk=DESK, scoring=LOOSE)
    report, ledger = run_session(snap, "test-desk", SESSION, market(session_bars()))

    assert report.filled == 1
    d = next(iter(ledger.decisions.values()))
    assert d["status"] == "filled" and d["setup"] == "orb" and d["side"] == "BUY"
    assert d["config_versions"]["setup_orb/default"] == 1 and "risk/default" in d["config_versions"]

    p = next(iter(ledger.positions.values()))
    assert p.opened_at == at(9, 35)
    assert p.entry_price == round(101.6 * (1 + 3 / 10_000), 2)  # next bar open + 3 bps slippage
    assert p.exit_reason == "target" and p.exit_price == d["target"]
    gross = round((p.exit_price - p.entry_price) * p.qty, 2)
    charges = round_trip(snap.paper, side="BUY", qty=p.qty, entry=p.entry_price, exit=p.exit_price).total
    assert p.gross_pnl == gross and p.charges == charges and p.net_pnl == round(gross - charges, 2)
    assert report.net == p.net_pnl
    # Size: notional cap (20% of 10L) binds before the risk cap.
    assert p.qty == min(int(1_000_000 * 0.005 / (d["entry"] - d["stop"])), int(200_000 / d["entry"]))


def test_unfilled_target_squares_off_at_1515():
    report, ledger = run_session(snapshot(desk=DESK, scoring=LOOSE), "test-desk", SESSION,
                                 market(session_bars(target_hit=False)))
    p = next(iter(ledger.positions.values()))
    assert p.exit_reason == "square_off" and p.closed_at == at(15, 15)


def test_strict_threshold_without_agents_vetoes_and_records_it():
    report, ledger = run_session(snapshot(desk=DESK, scoring={"score_threshold": 50, "strict_threshold": 95}),
                                 "test-desk", SESSION, market(session_bars()))
    assert report.filled == 0 and report.vetoed == 1
    d = next(iter(ledger.decisions.values()))
    assert d["review"]["mode"] == "deterministic" and d["final_qty"] == 0


def test_kill_switch_blocks_at_the_gate():
    report, ledger = run_session(snapshot(desk=DESK, scoring=LOOSE, firm={"trading_enabled": False}),
                                 "test-desk", SESSION, market(session_bars()))
    d = next(iter(ledger.decisions.values()))
    assert report.blocked == 1 and d["gate"]["checks"]["kill_switch"] is False


def test_agent_reduce_shrinks_the_position():
    answer = {"action": "reduce", "size_multiplier": 0.5, "confidence": 0.6, "reasons": ["thin volume"],
              "risks": []}
    gateway = Gateway({"anthropic": FakeAdapter(lambda m, s, u: answer)})
    snap = snapshot(desk=DESK, scoring={**LOOSE, "cio_grey_zone": 0})
    full, _ = run_session(snap, "test-desk", SESSION, market(session_bars()))
    half, ledger = run_session(snap, "test-desk", SESSION, market(session_bars()),
                               reviewer_factory=lambda lg: Reviewer(gateway, lg))
    assert half.trades[0]["qty"] == full.trades[0]["qty"] // 2
    assert half.llm_cost > 0 and len(ledger.agent_runs) == 1
