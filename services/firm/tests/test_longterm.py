"""Long-term desk: screen, sizing, the weekly run with agents, approvals and fills."""

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from orion.api.app import create_app
from orion.config.schema import LongTermConfig
from orion.data.candles import IST
from orion.firm.ledger import DbLedger
from orion.firm.review import Reviewer
from orion.llm.gateway import FakeAdapter, Gateway
from orion.longterm.desk import LongTermDesk, rebalance_due
from orion.longterm.screen import screen
from orion.longterm.sizing import Holding, Target, clamp_targets, orders_for

from .helpers import snapshot

NOW = datetime(2026, 12, 4, 18, 30, tzinfo=IST)  # Friday


def daily(drift: float, n: int = 300, start: float = 100.0, noise: float = 0.002, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rets = drift + rng.normal(0, noise, n)
    close = start * np.cumprod(1 + rets)
    idx = pd.date_range(end=NOW.date() - timedelta(days=1), periods=n, freq="B", tz=IST)
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                         "volume": 1e6}, index=idx)


BENCH = daily(0.0004, seed=0)
UNIVERSE = {"STRONG": daily(0.0025, seed=2), "STEADY": daily(0.0012, noise=0.001, seed=3),
            "WEAK": daily(-0.0015, seed=4), "NEW": daily(0.002, n=150, seed=5)}


# ---------------------------------------------------------------- screen ---


def test_screen_eligibility_and_ranking():
    rows = {r.symbol: r for r in screen(dict(UNIVERSE), BENCH)}
    assert rows["STRONG"].eligible and rows["STEADY"].eligible
    assert not rows["WEAK"].eligible and "uptrend" in rows["WEAK"].reason
    assert not rows["NEW"].eligible and "history" in rows["NEW"].reason
    assert {rows["STRONG"].rank, rows["STEADY"].rank} == {1, 2}
    assert rows["STRONG"].metrics["rs_12m"] > 0 and rows["WEAK"].metrics["above_200dma"] is False


# ---------------------------------------------------------------- sizing ---


CFG = LongTermConfig(max_position_pct=10, max_sector_pct=15, min_cash_pct=5, max_holdings=3, min_trade_inr=5000)


def test_limits_are_enforced_whatever_is_proposed():
    targets = [Target("HDFCBANK", 30, "buy", ""), Target("ICICIBANK", 10, "buy", ""), Target("TCS", 10, "buy", ""),
               Target("INFY", 10, "buy", "")]
    out, notes = clamp_targets(CFG, targets)
    w = {t.symbol: t.weight_pct for t in out}
    assert w["HDFCBANK"] == 10                   # position cap
    assert w["ICICIBANK"] == 5                   # banks sector cap 15% leaves 5
    assert w["TCS"] == 10 and w["INFY"] == 0     # max 3 holdings
    assert any("capped" in n for n in notes)


def test_orders_scale_buys_to_cash_and_exit_unwanted_holdings():
    holdings = {"OLD": Holding("OLD", 100, 500, 520)}  # ₹52,000
    targets = [Target("AAA", 10, "buy", "rank 1"), Target("BBB", 10, "buy", "rank 2")]
    orders, notes = orders_for(CFG, holdings, cash=20_000, prices={"AAA": 1000, "BBB": 500, "OLD": 520}, targets=targets)
    by = {o.symbol: o for o in orders}
    assert by["OLD"].side == "SELL" and by["OLD"].qty == 100 and by["OLD"].action == "exit"
    book = 20_000 + 52_000
    assert by["AAA"].qty == int(book * 0.10 / 1000) and by["BBB"].qty == int(book * 0.10 / 500)
    tiny, _ = orders_for(CFG, {}, cash=20_000, prices={"AAA": 1000}, targets=[Target("AAA", 10, "buy", "")])
    assert tiny == []  # ₹2,000 order is below the ₹5,000 minimum


def test_buys_shrink_when_cash_is_short():
    orders, notes = orders_for(CFG, {}, cash=50_000, prices={"AAA": 100, "BBB": 100},
                               targets=[Target("AAA", 50, "buy", ""), Target("BBB", 50, "buy", "")])
    spend = sum(o.notional for o in orders)
    assert spend <= 50_000 * 0.95 + 1


# ------------------------------------------------------------------- run ---


class FakeBroker:
    def __init__(self):
        self.series = {**UNIVERSE, "NIFTY": BENCH}

    def history(self, symbol, exchange, interval, start, end):
        df = self.series[symbol]
        return [{"timestamp": int(ts.timestamp()), "open": r.open, "high": r.high, "low": r.low, "close": r.close,
                 "volume": r.volume} for ts, r in df.iterrows()]


def thesis_or_pm(model, system, user):
    if "target portfolio" in user:
        return {"summary": "Start positions in the two strongest uptrends.",
                "positions": [{"symbol": "STRONG", "action": "buy", "target_weight_pct": 8, "reason": "leader"},
                              {"symbol": "STEADY", "action": "buy", "target_weight_pct": 1.5, "reason": "starter"},
                              {"symbol": "MADEUP", "action": "buy", "target_weight_pct": 9, "reason": "not allowed"}]}
    return {"conviction": 4, "thesis": "Leadership with a steady uptrend.", "risks": ["valuation"],
            "invalidation": "Close below the 200-day average."}


@pytest.mark.db
def test_weekly_run_with_agents_creates_orders_and_approvals(clean_engine):
    snap = snapshot()
    cfg = LongTermConfig(universe=list(UNIVERSE), shortlist_size=3, auto_approve_below_inr=50_000)
    adapter = FakeAdapter(thesis_or_pm)
    desk = LongTermDesk(clean_engine, FakeBroker(), Reviewer(Gateway({"anthropic": adapter}), DbLedger(clean_engine)))
    res = desk.run(snap, cfg, NOW, "manual")
    assert res.mode == "agents" and res.screened == 4 and res.shortlisted == 2
    by = {o.symbol: o for o in res.orders}
    assert set(by) == {"STRONG", "STEADY"}                       # the invented symbol was ignored
    assert by["STRONG"].target_weight_pct == 8
    with clean_engine.connect() as c:
        orders = {r.symbol: r for r in c.execute(text("select symbol, status, approval_required from lt_orders"))}
        theses = c.execute(text("select count(*) from lt_theses")).scalar_one()
        run = c.execute(text("select status, mode, pm_summary from lt_runs")).one()
    assert orders["STRONG"].status == "pending_approval"        # 8% of 10L = 80k ≥ 50k
    assert orders["STEADY"].status == "approved"                # 15k < 50k: auto-approved
    assert theses == 2 and run.status == "succeeded" and "strongest" in run.pm_summary
    assert "Planned: 2 buys, 0 sells; about 9% invested and 91% in cash" in run.pm_summary
    assert sum("research" in c["system"] or True for c in adapter.calls) == 3  # 2 theses + 1 PM call

    # a later run supersedes unfilled orders
    desk.run(snap, cfg, NOW + timedelta(days=7), "manual")
    with clean_engine.connect() as c:
        assert c.execute(text("select count(*) from lt_orders where status = 'cancelled'")).scalar_one() == 2


@pytest.mark.db
def test_without_agents_equal_weight_and_fills(clean_engine):
    snap = snapshot()
    cfg = LongTermConfig(universe=list(UNIVERSE), use_agents=False, max_holdings=2, auto_approve_below_inr=10**7)
    desk = LongTermDesk(clean_engine, FakeBroker(), None)
    res = desk.run(snap, cfg, NOW)
    assert res.mode == "deterministic" and {o.symbol for o in res.orders} == {"STRONG", "STEADY"}
    filled = desk.execute_approved(snap, lambda s: float(UNIVERSE[s]["close"].iloc[-1]), NOW + timedelta(days=3))
    assert filled == 2
    h = desk.holdings()
    assert set(h) == {"STRONG", "STEADY"}
    spent = sum(o.qty * o.price for o in res.orders)
    assert desk.cash(snap.firm.longterm_capital_inr) < snap.firm.longterm_capital_inr - spent * 0.99  # charges paid


@pytest.mark.db
def test_trend_break_forces_an_exit(clean_engine):
    snap = snapshot()
    with clean_engine.begin() as c:
        c.execute(text("insert into lt_holdings (symbol, qty, avg_cost, last_price) values ('WEAK', 100, 120, 90)"))
    cfg = LongTermConfig(universe=list(UNIVERSE), use_agents=False, auto_approve_below_inr=10**7)
    res = LongTermDesk(clean_engine, FakeBroker(), None).run(snap, cfg, NOW)
    weak = next(o for o in res.orders if o.symbol == "WEAK")
    assert weak.side == "SELL" and weak.qty == 100 and weak.action == "exit"


@pytest.mark.db
def test_approve_and_reject_endpoints(clean_engine):
    snap = snapshot()
    cfg = LongTermConfig(universe=list(UNIVERSE), use_agents=False, auto_approve_below_inr=0)
    LongTermDesk(clean_engine, FakeBroker(), None).run(snap, cfg, NOW)
    with TestClient(create_app(clean_engine, run_firm=False)) as c:
        pending = c.get("/api/longterm/orders?status=pending_approval").json()
        assert len(pending) == 2
        assert c.post(f"/api/longterm/orders/{pending[0]['id']}/approve").json()["status"] == "approved"
        assert c.post(f"/api/longterm/orders/{pending[1]['id']}/reject").json()["status"] == "rejected"
        assert c.post(f"/api/longterm/orders/{pending[1]['id']}/approve").status_code == 409
        book = c.get("/api/longterm/book").json()
        assert book["cash"] == book["capital"] and book["holdings"] == []
        run = c.get(f"/api/longterm/runs/{c.get('/api/longterm/runs').json()[0]['id']}").json()
        assert len(run["screen"]) == 4 and len(run["orders"]) == 2
        assert c.post("/api/longterm/run").status_code == 409  # no embedded runner in tests


def test_rebalance_due_weekly():
    fri_slot = datetime(2026, 12, 4, 18, 30, tzinfo=IST)
    assert rebalance_due(fri_slot + timedelta(minutes=1), "Fri", "18:30", None)
    assert not rebalance_due(fri_slot + timedelta(minutes=1), "Fri", "18:30", fri_slot)
    assert not rebalance_due(datetime(2026, 12, 7, 10, 0, tzinfo=IST), "Fri", "18:30", fri_slot)  # Monday after
    assert rebalance_due(datetime(2026, 12, 11, 18, 31, tzinfo=IST), "Fri", "18:30", fri_slot)    # next Friday
    assert not rebalance_due(datetime(2026, 12, 4, 18, 0, tzinfo=IST), "Fri", "18:30",
                             datetime(2026, 11, 27, 18, 30, tzinfo=IST))  # before this week's slot
