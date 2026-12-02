"""Phone widget: read-only summary behind a revocable key."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from orion.api.app import create_app
from orion.api.auth import LocalAuth

pytestmark = pytest.mark.db
GOOD = "Str0ng!pass"


def test_widget_key_lifecycle(clean_engine):
    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        assert c.get("/api/widget").status_code == 401
        made = c.post("/api/widget-keys", json={"name": "iPhone"}).json()
        key = made["key"]
        assert key.startswith("orw_") and made["prefix"] == key[:8]
        with clean_engine.connect() as conn:  # only the hash is stored
            assert key not in str(conn.execute(text("select * from widget_keys")).all())
        r = c.get("/api/widget", headers={"Authorization": f"Bearer {key}"})
        assert r.status_code == 200
        body = r.json()
        assert {"paper", "account", "halted", "positions", "pending_approvals"} <= body.keys()
        listed = c.get("/api/widget-keys").json()
        assert len(listed) == 1 and "key" not in listed[0] and listed[0]["last_used_at"]
        assert c.get("/api/widget", headers={"Authorization": "Bearer orw_wrong"}).status_code == 401
        assert c.delete(f"/api/widget-keys/{made['id']}").status_code == 200
        assert c.get("/api/widget", headers={"Authorization": f"Bearer {key}"}).status_code == 401
        assert c.get("/api/widget-keys").json() == []


def test_widget_key_opens_only_the_widget(clean_engine):
    with TestClient(create_app(clean_engine, run_firm=False, auth=LocalAuth(clean_engine, "x" * 40))) as c:
        c.post("/api/auth/setup", json={"username": "board", "email": "me@x.io", "password": GOOD})
        key = c.post("/api/widget-keys", json={}).json()["key"]
        c.post("/api/auth/logout")
        c.cookies.clear()
        h = {"Authorization": f"Bearer {key}"}
        assert c.get("/api/widget", headers=h).status_code == 200          # no session needed
        assert c.get("/api/decisions", headers=h).status_code == 401       # the key opens nothing else
        assert c.get("/api/widget-keys", headers=h).status_code == 401     # nor key management
        assert c.post("/api/widget-keys", json={}, headers=h).status_code == 401


def test_widget_summary_detail(clean_engine):
    import uuid
    from datetime import datetime, timedelta

    from orion.data.candles import IST
    from orion.firm.ledger import DbLedger, PositionRow

    now = datetime.now(IST).replace(second=0, microsecond=0)
    ledger = DbLedger(clean_engine, mode="live")

    def pos(symbol, side, entry, opened, **close):
        pid = str(uuid.uuid4())
        ledger.open_position(PositionRow(id=pid, desk_key="largecap-intraday", decision_id=None, symbol=symbol,
                                         exchange="NSE", side=side, qty=10, entry_price=entry, stop=entry - 5,
                                         target=entry + 10, opened_at=opened))
        if close:
            ledger.close_position(pid, **close)

    pos("INFY", "BUY", 100, now - timedelta(minutes=30), closed_at=now - timedelta(minutes=20), exit_price=110,
        exit_reason="target", net_pnl=90)
    pos("TCS", "SELL", 200, now - timedelta(minutes=25), closed_at=now - timedelta(minutes=10), exit_price=205,
        exit_reason="stop", net_pnl=-60)
    pos("ITC", "BUY", 300, now - timedelta(minutes=5))

    with TestClient(create_app(clean_engine, run_firm=False, auth=None)) as c:
        key = c.post("/api/widget-keys", json={}).json()["key"]
        d = c.get("/api/widget", headers={"Authorization": f"Bearer {key}"}).json()
        agents = c.get("/api/agents/status").json()

    assert [x[1] for x in d["curve"]] == [90, 30]  # cumulative, in closing order (open MTM is 0 here)
    assert d["win_rate"] == 0.5
    lc = next(x for x in d["desks"] if x["key"] == "largecap-intraday")
    assert lc["trades"] == 3 and lc["open"] == 1 and lc["pnl"] == 30
    assert d["trades"][0]["symbol"] == "ITC" and d["trades"][0]["open"]  # open positions first
    assert [t["symbol"] for t in d["trades"][1:]] == ["TCS", "INFY"]
    assert [(a["name"], a["status"]) for a in d["agents"]] == [(a["name"], a["status"]) for a in agents]
