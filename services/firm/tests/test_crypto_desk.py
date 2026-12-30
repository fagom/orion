from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

from orion.backtest.crypto_research import Variant, trend_signals
from orion.config.schema import AlertsConfig, CryptoConfig
from orion.crypto.desk import CryptoDesk, Market, last_closed_bar
from orion.crypto.signals import state
from orion.firm.review import ReviewStep
from orion.notify.alerts import crypto_alert

BAR = datetime(2026, 12, 24, 8, 0, tzinfo=UTC)          # the newest closed 4h bar starts here
NOW = BAR + timedelta(hours=4, seconds=30)
CFG = CryptoConfig(strategies=["donchian55"], use_agents=True)


def bars_ending(last_close: float, n: int = 300, end: datetime = BAR, base: float = 100.0) -> pd.DataFrame:
    idx = pd.date_range(end=end, periods=n, freq="4h", tz="UTC", name="ts")
    rng = np.random.default_rng(7)
    c = base + rng.normal(0, 0.3, n)
    c[-1] = last_close
    o = np.r_[c[0], c[:-1]]
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) + 0.2, "low": np.minimum(o, c) - 0.2, "close": c,
                         "volume": 1.0}, index=idx)


class FakeMarket:
    def __init__(self, frames: dict, ltp: float):
        self.frames, self.ltp = frames, ltp

    def market(self) -> Market:
        return Market(lambda s, i, a, b: self.frames[s], lambda s: {"ltp": self.ltp, "bid": self.ltp - 0.01,
                                                                    "ask": self.ltp + 0.01},
                      lambda s: 0.001)


class FakeReviewer:
    def __init__(self, outcome="approve", mult=1.0):
        self.outcome, self.mult, self.calls = outcome, mult, []

    def review_signal(self, snap, key, facts, label="", decision_id=None):
        self.calls.append(facts)
        self.decision_ids = [*getattr(self, "decision_ids", []), decision_id]
        return ReviewStep(key, "review", self.outcome, self.mult, f"{self.outcome} for test", None)


SNAP = SimpleNamespace(scoring=SimpleNamespace(on_agent_error="reject"))


def desk(engine, fm, reviewer=None, events=None):
    return CryptoDesk(engine, fm.market(), reviewer, on_event=(events.append if events is not None else None))


def rows(engine, sql):
    with engine.connect() as c:
        return [dict(r) for r in c.execute(text(sql)).mappings()]


def test_last_closed_bar_waits_for_the_settle():
    assert last_closed_bar(CFG, BAR + timedelta(hours=4, seconds=30)) == BAR
    assert last_closed_bar(CFG, BAR + timedelta(hours=4, seconds=5)) == BAR - timedelta(hours=4)


@pytest.mark.parametrize("strategy,variant", [
    ("donchian55", Variant("d", "donchian", "4h", (("n", 55), ("stop_atr", 2.0)), "opposite")),
    ("ema20_50", Variant("e", "ema_cross", "4h", (("fast", 20), ("slow", 50), ("stop_atr", 2.0)), "opposite")),
])
def test_live_rule_matches_the_researched_rule(strategy, variant):
    rng = np.random.default_rng(3)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, 700)))
    idx = pd.date_range("2026-01-01", periods=700, freq="4h", tz="UTC")
    o = np.r_[c[0], c[:-1]]
    b = pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.01, "low": np.minimum(o, c) * 0.99, "close": c,
                      "volume": 1.0}, index=idx)
    entry, exit_now = trend_signals(b, variant)
    cfg = CryptoConfig()
    checked = 0
    for i in range(400, 700):
        st = state(strategy, b.iloc[: i + 1], cfg)
        ref = entry(i)
        assert (st.entry if st else None) == (ref.side if ref else None), i
        if ref:
            assert st.stop == pytest.approx(ref.stop, rel=1e-9)
        assert st.exit_long == bool(exit_now(i, "BUY")) and st.exit_short == bool(exit_now(i, "SELL"))
        checked += 1
    assert checked == 300


def test_breakout_enters_sized_to_risk_then_exits_on_the_channel(clean_engine):
    events: list = []
    fm = FakeMarket({s: bars_ending(103.0) for s in CFG.symbols}, ltp=103.0)
    rv = FakeReviewer()
    d = desk(clean_engine, fm, rv, events)
    res = d.evaluate(CFG, SNAP, NOW)
    assert res.status == "succeeded" and res.signals == 3
    pos = rows(clean_engine, "select * from cr_positions where status = 'open' order by symbol")
    assert len(pos) == 3 and {p["side"] for p in pos} == {"BUY"}
    p = pos[0]
    risk = float(p["qty"]) * (float(p["entry_price"]) - float(p["initial_stop"]))
    assert risk == pytest.approx(10_000 * 0.25 / 100, rel=0.01)          # 0.25% of the rule's capital
    assert float(p["entry_price"]) == pytest.approx(103.01)                # bought at the ask
    assert rv.calls and rv.calls[0]["side"] == "BUY" and "btc_context" in rv.calls[1]
    assert [e["event"] for e in events] == ["entry"] * 3
    assert d.evaluate(CFG, SNAP, NOW).note == "already evaluated"

    # the shared ledger shows the same: one scan, a filled decision per entry, rupee-priced positions on book crypto
    scans = rows(clean_engine, "select * from scan_runs where desk_key = 'crypto'")
    assert len(scans) == 1 and scans[0]["candidates"] == 3 and scans[0]["finished_at"] is not None
    assert any("Donchian: long signal" in line for line in scans[0]["trace_summary"])
    decs = rows(clean_engine, "select * from decisions where desk_key = 'crypto' order by symbol")
    assert [x["status"] for x in decs] == ["filled"] * 3 and decs[0]["exchange"] == "CRYPTO"
    assert decs[0]["review"]["mode"] == "agent" and decs[0]["review"]["steps"][0]["outcome"] == "approve"
    assert str(decs[0]["scan_run_id"]) == str(scans[0]["id"]) and decs[0]["target"] is None
    assert set(rv.decision_ids) == {str(x["id"]) for x in decs}                  # agent runs link to the decision
    shared = rows(clean_engine, "select * from positions where book = 'crypto' order by symbol")
    assert len(shared) == 3 and {str(x["id"]) for x in shared} == {str(x["id"]) for x in pos}
    assert shared[0]["qty"] == round(float(p["qty"]) / 0.001) and float(shared[0]["multiplier"]) == pytest.approx(0.088)
    assert {str(x["position_id"]) for x in decs} == {str(x["id"]) for x in shared}
    from orion.firm.ledger import DbLedger
    assert DbLedger(clean_engine).open_positions() == []          # the intraday engine never sees crypto positions

    # next bar closes far below the 27-bar exit channel: every position closes on the signal, with fees
    nxt = BAR + timedelta(hours=4)
    fm.frames = {s: pd.concat([bars_ending(103.0), bars_ending(95.0, n=1, end=nxt)]) for s in CFG.symbols}
    fm.ltp = 95.0
    res = d.evaluate(CFG, SNAP, nxt + timedelta(hours=4, seconds=30))
    assert res.status == "succeeded"
    closed = rows(clean_engine, "select * from cr_positions where status = 'closed'")
    assert len(closed) == 3 and all(c["exit_reason"] == "signal" and float(c["fees"]) > 0 for c in closed)
    c0 = closed[0]
    assert float(c0["net_pnl"]) == pytest.approx(float(c0["gross_pnl"]) - float(c0["fees"]), abs=1e-3)
    assert events[-1]["event"] == "exit" and events[-1]["r"] < 0
    book = d.book(CFG)
    assert book["rules"][0]["trades"] == 3 and book["rules"][0]["realized"] < 0
    sp = {str(x["id"]): x for x in rows(clean_engine, "select * from positions where book = 'crypto'")}
    for c in closed:
        x = sp[str(c["id"])]
        assert x["exit_reason"] == "signal" and x["closed_at"] is not None
        assert float(x["net_pnl"]) == pytest.approx(float(c["net_pnl"]) * CFG.usdt_inr, abs=0.02)   # rupees


def test_monitor_closes_a_position_at_its_stop(clean_engine):
    fm = FakeMarket({s: bars_ending(103.0) for s in CFG.symbols}, ltp=103.0)
    d = desk(clean_engine, fm, None)
    d.evaluate(CFG.model_copy(update={"use_agents": False}), None, NOW)
    stop = float(rows(clean_engine, "select stop from cr_positions limit 1")[0]["stop"])
    fm.ltp = stop + 0.5
    assert d.monitor(CFG, NOW + timedelta(minutes=1)) == 0
    fm.ltp = stop - 0.1
    assert d.monitor(CFG, NOW + timedelta(minutes=2)) == 3
    assert {r["exit_reason"] for r in rows(clean_engine, "select exit_reason from cr_positions")} == {"stop"}


@pytest.mark.parametrize("outcome,policy,status", [
    ("reject", "reject", "vetoed"),
    ("error", "reject", "vetoed"),
    ("error", "deterministic_strict", "filled"),
    ("reduce", "reject", "filled"),
])
def test_review_outcomes(clean_engine, outcome, policy, status):
    fm = FakeMarket({s: bars_ending(103.0) for s in CFG.symbols}, ltp=103.0)
    snap = SimpleNamespace(scoring=SimpleNamespace(on_agent_error=policy))
    d = desk(clean_engine, fm, FakeReviewer(outcome, 0.5 if outcome == "reduce" else 0.0))
    d.evaluate(CFG, snap, NOW)
    sigs = rows(clean_engine, "select status, review from cr_signals")
    assert {s["status"] for s in sigs} == {status}
    assert {x["status"] for x in rows(clean_engine, "select status from decisions")} == {status}
    if outcome == "reduce":
        p = rows(clean_engine, "select qty, entry_price, initial_stop from cr_positions limit 1")[0]
        risk = float(p["qty"]) * (float(p["entry_price"]) - float(p["initial_stop"]))
        assert risk == pytest.approx(12.5, rel=0.05)


def test_no_data_until_every_contract_has_the_bar(clean_engine):
    frames = {s: bars_ending(103.0) for s in CFG.symbols}
    frames["SOLUSDFUT"] = bars_ending(103.0, end=BAR - timedelta(hours=4))
    d = desk(clean_engine, FakeMarket(frames, 103.0), None)
    res = d.evaluate(CFG, None, NOW)
    assert res.status == "no_data" and not rows(clean_engine, "select 1 from cr_positions")
    assert not d.evaluated(BAR)


def test_crypto_alert_text():
    cfg = AlertsConfig(enabled=True)
    n = crypto_alert(cfg, {"event": "entry", "strategy": "donchian55", "symbol": "BTCUSDFUT", "side": "BUY",
                           "qty": 0.012, "price": 97000.5, "stop": 95000.0, "position_id": "x"})
    assert n["title"] == "Crypto · BUY BTC (Donchian)" and n["url"] == "/crypto"
    n = crypto_alert(cfg, {"event": "exit", "strategy": "ema20_50", "symbol": "SOLUSDFUT", "side": "SELL", "qty": 1,
                           "entry": 200, "price": 190, "net_pnl": 9.8, "r": 1.96, "reason": "signal", "position_id": "y"})
    assert n["title"] == "Crypto · SOL +9.80 USDT (+1.96R)" and "Trend over" in n["body"]


def test_book_endpoint(clean_engine):
    from fastapi.testclient import TestClient

    from orion.api.app import create_app

    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        r = c.get("/api/crypto/book").json()
        assert [x["strategy"] for x in r["rules"]] == ["donchian55", "ema20_50"] and r["open"] == []
        assert c.get("/api/crypto/signals").json() == [] and c.get("/api/crypto/runs").json() == []
        assert c.post("/api/crypto/evaluate").status_code == 409


def test_shared_pages_list_the_crypto_desk_and_its_rupee_pnl(clean_engine, monkeypatch):
    from fastapi.testclient import TestClient

    from orion.api.app import create_app

    monkeypatch.setattr("orion.data.openalgo_client.crypto_configured", lambda settings=None: True)
    fm = FakeMarket({s: bars_ending(103.0) for s in CFG.symbols}, ltp=103.0)
    d = desk(clean_engine, fm, None)
    d.evaluate(CFG.model_copy(update={"use_agents": False}), None, NOW)
    fm.ltp = 104.0
    d.monitor(CFG, NOW + timedelta(minutes=1))
    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        desks = {x["desk_key"]: x for x in c.get("/api/desks/status").json()}
        assert desks["crypto"]["in_session"] and desks["crypto"]["name"] == "Crypto desk"
        agents = {a["key"]: a for a in c.get("/api/agents/status").json()}
        assert agents["crypto-analyst"]["status"] == "on_duty"
        assert "crypto" not in (agents.get("cio") or {}).get("desks", [])
        st = c.get("/api/firm/status").json()
        assert st["crypto"]["open_positions"] == 3 and st["crypto"]["unrealized_pnl"] > 0
        assert st["open_positions"] >= 3
        assert len(c.get("/api/positions?status=open").json()) == 3
        assert any(e["desk"] == "crypto" for e in c.get("/api/live?hours=168").json()["events"])
        key = c.post("/api/widget-keys", json={}).json()["key"]
        widget = c.get("/api/widget", headers={"Authorization": f"Bearer {key}"})
        assert widget.status_code == 200 and "crypto" in {x["key"] for x in widget.json()["desks"]}


def test_funding_rates_are_fetched_even_just_after_boot(monkeypatch):
    import httpx

    from orion.crypto import live

    monkeypatch.setattr(live.time, "monotonic", lambda: 20.0)
    body = {"prices": {"B-BTC_USDT": {"fr": 0.0001, "mp": 100.0}}}
    rates = live.FundingRates(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body)))
    assert rates("BTCUSDFUT") == (0.0001, 100.0)


def test_funding_is_charged_at_each_settlement_held_through(clean_engine):
    import httpx

    from orion.crypto.live import FundingRates, coindcx_pair

    assert coindcx_pair("BTCUSDFUT") == "B-BTC_USDT"
    fm = FakeMarket({s: bars_ending(103.0) for s in CFG.symbols}, ltp=103.0)
    m = fm.market()
    body = {"prices": {coindcx_pair(s): {"fr": 0.0001, "mp": 100.0, "ls": 99.0} for s in CFG.symbols}}
    m.funding = FundingRates(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body)))
    d = CryptoDesk(clean_engine, m, None)
    cfg = CFG.model_copy(update={"use_agents": False})
    d.evaluate(cfg, None, NOW)                                   # entered at NOW (00:00:30 UTC + 4h bar)
    entry_at = rows(clean_engine, "select entry_at from cr_positions limit 1")[0]["entry_at"]
    first = entry_at.replace(minute=0, second=0, microsecond=0) + timedelta(hours=8 - entry_at.hour % 8)
    assert d.settle_funding(cfg, first - timedelta(minutes=1)) == 0
    assert d.settle_funding(cfg, first + timedelta(minutes=1)) == 3          # one per position
    assert d.settle_funding(cfg, first + timedelta(minutes=2)) == 0          # never twice
    p = rows(clean_engine, "select * from cr_positions where symbol = 'BTCUSDFUT'")[0]
    assert float(p["funding"]) == pytest.approx(-0.0001 * float(p["qty"]) * 100.0)   # a long pays a positive rate
    # down for a day: the missed settlements are booked once each
    assert d.settle_funding(cfg, first + timedelta(hours=24, minutes=1)) == 9
    p = rows(clean_engine, "select * from cr_positions where symbol = 'BTCUSDFUT'")[0]
    paid = float(p["funding"])
    assert paid == pytest.approx(-4 * 0.0001 * float(p["qty"]) * 100.0)
    # the close nets it in, in USDT and in the shared rupee ledger
    fm.ltp = float(p["stop"]) - 0.1
    d.monitor(cfg.model_copy(update={"funding": False}), first + timedelta(hours=25))
    c = rows(clean_engine, "select * from cr_positions where symbol = 'BTCUSDFUT'")[0]
    assert float(c["net_pnl"]) == pytest.approx(float(c["gross_pnl"]) - float(c["fees"]) + paid, abs=1e-3)
    sp = rows(clean_engine, f"select * from positions where id = '{c['id']}'")[0]
    assert float(sp["charges"]) == pytest.approx((float(c["fees"]) - paid) * cfg.usdt_inr, abs=0.02)
    assert d.book(cfg)["rules"][0]["funding"] == pytest.approx(3 * paid, abs=0.01)   # rounded to cents
