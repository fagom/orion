"""The live view: a real engine session (database ledger, scripted agents) shows up in /api/live as one ordered
stream (scan, proposal, strategist, analyst, gate, fill) and as a journey through the stations."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from orion.api.app import create_app
from orion.api.live import journey
from orion.firm.intraday import IntradayEngine
from orion.firm.ledger import DbLedger
from orion.firm.market import ReplayMarket
from orion.firm.review import Reviewer
from orion.llm.gateway import FakeAdapter, Gateway

from .helpers import at, snapshot
from .test_option_strategist import OPT_EXP, FakeChains, FakeExpiries, chain, desk_for_test, strategist_says
from .test_options import option_bars, scaled
from .test_quant import orb_session

pytestmark = pytest.mark.db


def test_journey_maps_steps_to_stations_and_ends_where_it_stopped():
    base = {"id": "d1", "created_at": "2026-12-02T19:45:00+05:30", "desk_key": "mcx-options", "symbol": "X",
            "side": "BUY", "setup": "ema_pullback", "score": 66.6, "features": {"index_side": "SELL"}}
    vetoed = journey({**base, "status": "vetoed", "review": {"steps": [
        {"purpose": "strike_selection", "outcome": "approve", "agent_key": "options-strategist"},
        {"purpose": "review", "outcome": "reject", "agent_key": "commodities-analyst", "note": "weak trend"}]}})
    assert [s["station"] for s in vetoed["stations"]] == ["scanner", "strategist", "analyst"]
    assert vetoed["result"] == "vetoed" and vetoed["end"] == "analyst" and vetoed["side"] == "SELL"
    blocked = journey({**base, "status": "blocked", "review": {"steps": [{"purpose": "sizing", "outcome": "reject"}]},
                       "gate": {"action": "block", "reasons": ["Too small"]}})
    assert blocked["end"] == "gate" and blocked["result"] == "blocked"
    filled = journey({**base, "status": "filled", "final_qty": 1, "entry": 311.45,
                      "review": {"steps": [{"purpose": "review", "outcome": "approve"}]},
                      "gate": {"action": "allow", "reasons": []}})
    assert [s["station"] for s in filled["stations"]] == ["scanner", "analyst", "gate", "fill"]


def test_live_feed_streams_a_real_session(clean_engine):
    exp = OPT_EXP.strftime("%d%b%y").upper()
    snap = snapshot(desk=desk_for_test(), scoring={"score_threshold": 50, "strict_threshold": 50, "cio_grey_zone": 0})
    bars = {("CRUDEOIL18DEC26FUT", "5m"): scaled(orb_session())}
    for root in ("CRUDEOIL", "CRUDEOILM"):
        for i, k in enumerate(range(4800, 5201, 50)):
            bars[(f"{root}{exp}{k}CE", "5m")] = option_bars(max(5.0, 120 - (i - 4) * 40), jump_at=None, jump=0)
    ledger = DbLedger(clean_engine, mode="live")
    pick = {"action": "buy", "symbol": f"CRUDEOILM{exp}5000CE", "confidence": 0.7, "reasons": ["mini ATM, liquid"]}
    reviewer = Reviewer(Gateway({"anthropic": FakeAdapter(strategist_says(pick))}), ledger)
    engine = IntradayEngine(ledger, ReplayMarket(bars, "5m"), reviewer, FakeExpiries(), None,
                            chains=FakeChains({"CRUDEOIL": chain("CRUDEOIL"), "CRUDEOILM": chain("CRUDEOILM")}))
    t = at(9, 20)
    while t <= at(10, 0):
        engine.monitor(snap, t)
        engine.scan(snap, "test-desk", t)
        t += timedelta(minutes=5)

    # Fills are stamped with the replayed session's time (a fixed past date); bring them into the API's window.
    with clean_engine.begin() as cx:
        cx.execute(text("update positions set opened_at = now() - interval '1 hour', "
                        "closed_at = case when closed_at is null then null else now() - interval '30 minutes' end"))
    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        body = c.get("/api/live", params={"hours": 168}).json()
    kinds = {e["kind"] for e in body["events"]}
    assert {"scan", "proposal", "agent", "gate", "fill"} <= kinds
    ats = [e["at"] for e in body["events"]]
    assert ats == sorted(ats, reverse=True)
    strat = next(e for e in body["events"] if e["kind"] == "agent" and e["purpose"] == "strike_selection")
    assert strat["outcome"] == "buy" and strat["text"] == "mini ATM, liquid" and strat["decision_id"]
    (j,) = body["journeys"]
    assert j["result"] == "filled" and [s["station"] for s in j["stations"]] == [
        "scanner", "strategist", "analyst", "gate", "fill"]
    assert body["stations"][0] == "scanner"

    # Each scan keeps its trace: what was fetched, each setup check, the score, and how the decision ended.
    scan_ev = next(e for e in body["events"] if e["kind"] == "scan" and e["outcome"] == "info")
    assert scan_ev["scan_id"] and scan_ev["items"] and scan_ev["items"][0].startswith("CRUDEOIL")
    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        listed = c.get("/api/scans", params={"desk": "test-desk"}).json()
        details = [c.get(f"/api/scans/{x['id']}").json() for x in listed if x["candidates"]]
    detail = next(d for d in details if d["decisions"])  # the scan that traded
    kinds = [st["kind"] for st in detail["trace"]]
    for k in ("context", "fetch", "regime", "setup", "score", "decision"):
        assert k in kinds, k
    assert kinds.index("fetch") < kinds.index("setup") < kinds.index("score") < kinds.index("decision")
    dec_step = next(st for st in detail["trace"] if st["kind"] == "decision")
    assert dec_step["outcome"] == "filled" and dec_step["decision_id"] == detail["decisions"][0]["id"]
    assert {r["purpose"] for r in detail["decisions"][0]["agent_runs"]} >= {"strike_selection"}
    assert detail["summary"] and listed and all(s["has_trace"] for s in listed)
    # quiet scans say why for every instrument
    quiet = [s for s in listed if s["candidates"] == 0]
    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        q = c.get(f"/api/scans/{quiet[0]['id']}").json()
    assert any(st["kind"] == "setup" and st["outcome"] == "miss" for st in q["trace"]) \
        or any(st["kind"] == "fetch" and st["outcome"] != "ok" for st in q["trace"])

    # hours=0 is "today" (since midnight IST): once the session is from an earlier day it must not show at the open
    with clean_engine.begin() as cx:
        cx.execute(text("update scan_runs set started_at = started_at - interval '2 days', "
                        "finished_at = finished_at - interval '2 days'"))
        cx.execute(text("update decisions set created_at = created_at - interval '2 days'"))
        cx.execute(text("update agent_runs set created_at = created_at - interval '2 days', "
                        "finished_at = finished_at - interval '2 days'"))
        cx.execute(text("update positions set opened_at = opened_at - interval '2 days', "
                        "closed_at = closed_at - interval '2 days'"))
    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        today = c.get("/api/live", params={"hours": 0}).json()
        week = c.get("/api/live", params={"hours": 168}).json()
    assert today["events"] == [] and today["journeys"] == []
    assert len(week["journeys"]) == 1
