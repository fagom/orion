import pytest
from fastapi.testclient import TestClient

from orion.api.app import create_app

pytestmark = pytest.mark.db


@pytest.fixture
def client(clean_engine):
    with TestClient(create_app(clean_engine, run_firm=False)) as c:
        yield c


def test_kinds_expose_json_schema(client):
    kinds = {k["kind"]: k for k in client.get("/api/config/kinds").json()}
    assert {"firm", "risk", "agent", "desk"} <= kinds.keys()
    risk_prop = kinds["risk"]["schema"]["properties"]["risk_per_trade_pct"]
    assert risk_prop["maximum"] == 2.0 and risk_prop["x-orion-risk"] == "increase"


def test_save_conflict_and_validation_errors(client):
    doc = client.get("/api/config/risk/default").json()
    ok = client.put("/api/config/risk/default",
                    json={"data": {**doc["data"], "max_open_positions": 4}, "base_version": doc["version"]})
    assert ok.status_code == 200 and ok.json()["version"] == doc["version"] + 1

    stale = client.put("/api/config/risk/default",
                       json={"data": doc["data"], "base_version": doc["version"]})
    assert stale.status_code == 409 and stale.json()["current_version"] == doc["version"] + 1

    bad = client.put("/api/config/risk/default",
                     json={"data": {**doc["data"], "risk_per_trade_pct": 9}, "base_version": doc["version"] + 1})
    assert bad.status_code == 422 and bad.json()["fields"][0]["loc"] == ["risk_per_trade_pct"]


def test_create_and_archive_agent(client):
    body = {"key": "fx-analyst", "data": {"name": "FX Analyst", "role": "desk_analyst",
                                               "reports_to": "cio"}}
    assert client.post("/api/config/agent", json=body).status_code == 201
    assert client.post("/api/config/agent/fx-analyst/archive", json={"archived": True}).json()["archived"]
    keys = [a["key"] for a in client.get("/api/config/agent").json()]
    assert "fx-analyst" not in keys and "cio" in keys


def test_singleton_cannot_be_created_or_archived(client):
    assert client.post("/api/config/firm", json={"key": "x", "data": {}}).status_code == 400
    assert client.post("/api/config/firm/default/archive", json={"archived": True}).status_code == 400


def test_activity_feed(client):
    acts = client.get("/api/activity?limit=5").json()
    assert acts and acts[0]["action"] == "config.created"
