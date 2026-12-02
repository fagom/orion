import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from orion.api.app import create_app
from orion.data.candles import IST
from orion.firm.ledger import AgentRunRow, DbLedger, PositionRow

pytestmark = pytest.mark.db


@pytest.fixture
def seeded(clean_engine):
    now = datetime.now(IST).replace(second=0, microsecond=0)
    ledger = DbLedger(clean_engine, mode="live")
    scan = ledger.start_scan("largecap-intraday", now)
    did = ledger.insert_decision({
        "session_date": now.date(), "desk_key": "largecap-intraday", "scan_run_id": scan, "symbol": "INFY",
        "exchange": "NSE", "side": "BUY", "setup": "orb", "bar_ts": now, "score": 72.5,
        "score_parts": {"total": 72.5}, "entry": 1500, "stop": 1490, "target": 1520, "proposed_qty": 100,
        "status": "reviewing", "config_versions": {"risk/default": 1},
    })
    ledger.save_agent_run(AgentRunRow(id=str(uuid.uuid4()), decision_id=did, agent_key="largecap-analyst",
                                      agent_version=1, role="desk_analyst", purpose="review", status="succeeded",
                                      model="claude-haiku-5-5", cost_usd=0.0002,
                                      verdict={"action": "approve", "reasons": ["clean"]}))
    pid = str(uuid.uuid4())
    ledger.open_position(PositionRow(id=pid, desk_key="largecap-intraday", decision_id=did, symbol="INFY",
                                     exchange="NSE", side="BUY", qty=100, entry_price=1500.45, stop=1490,
                                     target=1520, opened_at=now))
    ledger.update_decision(did, status="filled", final_qty=100, position_id=pid,
                           review={"approved": True, "mode": "agents", "steps": []})
    ledger.finish_scan(scan, symbols=20, candidates=1)
    with TestClient(create_app(clean_engine, run_firm=False)) as c:
        yield c, did


def test_decision_list_and_detail(seeded):
    c, did = seeded
    rows = c.get("/api/decisions").json()
    assert rows[0]["id"] == did and rows[0]["status"] == "filled" and rows[0]["review_mode"] == "agents"
    d = c.get(f"/api/decisions/{did}").json()
    assert d["agent_runs"][0]["agent_key"] == "largecap-analyst"
    assert d["position"]["qty"] == 100 and d["config_versions"] == {"risk/default": 1}
    assert c.get(f"/api/decisions/{uuid.uuid4()}").status_code == 404


def test_positions_status_costs_scans(seeded):
    c, _ = seeded
    assert len(c.get("/api/positions?status=open").json()) == 1
    assert c.get("/api/positions?status=closed").json() == []
    s = c.get("/api/firm/status").json()
    assert s["open_positions"] == 1 and s["filled"] == 1 and s["month_llm_usd"] == pytest.approx(0.0002)
    costs = c.get("/api/costs").json()
    assert costs["by_agent"][0]["agent_key"] == "largecap-analyst"
    assert c.get("/api/scans").json()[0]["candidates"] == 1
    assert c.get("/api/agent-runs?agent=largecap-analyst").json()[0]["symbol"] == "INFY"
    daily = c.get("/api/charts/daily").json()
    assert daily["decisions"][0]["status"] == "filled"


def test_scan_unknown_desk(seeded):
    c, _ = seeded
    assert c.post("/api/desks/nope/scan").status_code == 404


def test_account_endpoint_and_resume(seeded, clean_engine):
    from sqlalchemy import text as sql
    c, _ = seeded
    today = datetime.now(IST).date()
    with clean_engine.begin() as conn:
        conn.execute(sql("insert into account_snapshots (session_date, available_cash, utilised, collateral, "
                         "broker_day_pnl, paper_day_pnl) values (:d, 400000, 100000, 0, -2500, -800)"), {"d": today})
    a = c.get("/api/account").json()
    assert a["balance"] == 500000 and a["loss_limit_inr"] == 10000 and a["halted"] is False
    assert a["paper_loss_limit_inr"] == round(a["paper_capital_inr"] * 0.02, 2) > 0
    assert c.post("/api/account/resume").status_code == 409
    DbLedger(clean_engine).halt_day(today, source="manual", reason="test halt")
    assert c.get("/api/account").json()["halted"] is True
    assert c.post("/api/account/resume").status_code == 200
    assert c.get("/api/account").json()["halted"] is False
    assert c.get("/api/runner").json()["embedded"] is False
