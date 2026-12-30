"""Desk schedule, agent duty, the no-agents-outside-the-entry-window rule, and the trade journal."""

import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from orion.api.app import create_app
from orion.config.defaults import default_desks, futures_desk_template
from orion.data.candles import IST
from orion.firm.intraday import entries_closed
from orion.firm.journal import write_journal
from orion.firm.ledger import DbLedger, PositionRow
from orion.firm.review import Reviewer
from orion.firm.schedule import agent_duty, desk_schedule
from orion.llm.gateway import FakeAdapter, Gateway, LlmError

from .helpers import snapshot

MCX = futures_desk_template()
OPT = default_desks()["index-options"]
WED = datetime(2026, 12, 2, tzinfo=IST).date()


def t(hh, mm, day=WED):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST)


def two_desks():
    snap = snapshot(desk=OPT)
    return snap.__class__(**{**snap.__dict__, "desks": {"index-options": OPT, "mcx-futures": MCX}})


# --------------------------------------------------------------- schedule ---


def test_options_desk_schedule_through_the_day():
    snap = two_desks()
    before = desk_schedule(snap, "index-options", t(8, 50))
    assert not before["in_session"] and before["next_scan_at"] == t(9, 30, ).replace(second=5).isoformat()
    mid = desk_schedule(snap, "index-options", t(10, 7))
    assert mid["in_session"] and mid["entries_open"] and mid["next_scan_at"] == t(10, 15).replace(second=5).isoformat()
    late = desk_schedule(snap, "index-options", t(14, 50))
    assert late["in_session"] and not late["entries_open"]  # entries stop at 14:30
    after = desk_schedule(snap, "index-options", t(16, 0))
    assert not after["in_session"] and after["next_scan_at"].startswith("2026-12-03T09:30")


def test_friday_evening_next_scan_is_monday():
    fri = datetime(2026, 12, 4, 23, 50, tzinfo=IST)
    s = desk_schedule(two_desks(), "mcx-futures", fri)
    assert s["next_scan_at"] == "2026-12-07T09:05:05+05:30"  # default MCX desk: opens 09:00, first 5m bar closes 09:05


def test_agent_duty():
    snap = two_desks()
    desks = {k: desk_schedule(snap, k, t(10, 0)) for k in snap.desks}
    assert agent_duty(snap, "options-analyst", desks, t(10, 0))["duty"] == "on_duty"
    off = agent_duty(snap, "commodities-analyst", {k: desk_schedule(snap, k, t(8, 0)) for k in snap.desks}, t(8, 0))
    assert off["duty"] == "off_duty" and "MCX Futures opens 09:00" in off["note"]
    assert agent_duty(snap, "cio", desks, t(10, 0))["duty"] == "on_duty"
    assert agent_duty(snap, "journal", desks, t(10, 0))["duty"] == "scheduled"
    assert agent_duty(snap, "portfolio-manager", desks, t(10, 0))["duty"] == "scheduled"
    research = agent_duty(snap, "strategy-researcher", desks, t(10, 0))
    assert research["duty"] == "scheduled" and research["next"] == "Sat 09:00"


def test_no_agent_calls_when_the_gate_would_refuse():
    snap = two_desks()
    assert entries_closed(snap, "index-options", t(10, 0), None) is None
    assert "last entry" in entries_closed(snap, "index-options", t(14, 45), None)
    assert "halted" in entries_closed(snap, "index-options", t(10, 0), "loss limit")
    assert "first allowed" in entries_closed(snap, "index-options", t(9, 17), None)


# ---------------------------------------------------------------- journal ---


def closed_trade(engine, net=-1200.0):
    led = DbLedger(engine, mode="live")
    pid = str(uuid.uuid4())
    led.open_position(PositionRow(id=pid, desk_key="index-options", decision_id=None, symbol="NIFTY08DEC2625900CE",
                                  exchange="NFO", side="BUY", qty=1, entry_price=120, stop=90, target=150,
                                  opened_at=t(10, 0), instrument="options", underlying="NIFTY", multiplier=65))
    led.close_position(pid, closed_at=t(11, 0), exit_price=101.5, exit_reason="stop", gross_pnl=net + 60,
                       charges=60, net_pnl=net, last_price=101.5)
    return pid


ENTRY = {"grade": "acceptable", "summary": "Bought an ATM call on a pullback; the index reversed.",
         "entry_timing": "Entry followed the signal bar.", "exit_timing": "The stop did its job.",
         "lesson": "Avoid pullback entries right after a gap fade.", "tags": ["options", "stop"]}


@pytest.mark.db
def test_journal_writes_once_per_trade(clean_engine):
    pid = closed_trade(clean_engine)
    adapter = FakeAdapter(lambda m, s, u: ENTRY)
    reviewer = Reviewer(Gateway({"anthropic": adapter}), DbLedger(clean_engine))
    res = write_journal(clean_engine, reviewer, snapshot(), t(15, 45))
    assert res.written == 1 and res.failed == 0
    assert "NIFTY08DEC2625900CE" in adapter.calls[0]["user"] and '"minutes_held": 60' in adapter.calls[0]["user"]
    assert '"traded_after_risk_gate": 1' in adapter.calls[0]["user"]
    assert write_journal(clean_engine, reviewer, snapshot(), t(23, 45)).written == 0  # already journaled
    with clean_engine.connect() as c:
        row = c.execute(text("select grade, lesson, tags from journal_entries where position_id = :p"), {"p": pid}).one()
        run = c.execute(text("select purpose, agent_key from agent_runs")).one()
    assert row.grade == "acceptable" and row.tags == ["options", "stop"]
    assert (run.purpose, run.agent_key) == ("journal", "journal")


@pytest.mark.db
def test_journal_failure_is_retried_next_time(clean_engine):
    closed_trade(clean_engine)
    reviewer = Reviewer(Gateway({"anthropic": FakeAdapter(lambda m, s, u: LlmError("down"))}), DbLedger(clean_engine))
    assert write_journal(clean_engine, reviewer, snapshot(), t(15, 45)).failed == 1
    ok = Reviewer(Gateway({"anthropic": FakeAdapter(lambda m, s, u: ENTRY)}), DbLedger(clean_engine))
    assert write_journal(clean_engine, ok, snapshot(), t(23, 45)).written == 1
    assert write_journal(clean_engine, None, snapshot(), t(23, 46)).skipped_reason == "no LLM provider configured"


@pytest.mark.db
def test_status_and_journal_endpoints(clean_engine):
    closed_trade(clean_engine, net=800.0)
    with TestClient(create_app(clean_engine, run_firm=False)) as c:
        desks = {d["desk_key"]: d for d in c.get("/api/desks/status").json()}
        assert {"index-options", "mcx-options"} <= desks.keys() and "mcx-futures" not in desks and "next_scan_at" in desks["index-options"]
        agents = c.get("/api/agents/status").json()
        statuses = {a["key"]: a["status"] for a in agents}
        assert statuses["strategy-researcher"] == "scheduled" and statuses["journal"] == "scheduled"
        assert statuses["portfolio-manager"] == "scheduled"
        stats = c.get("/api/journal/stats").json()
        assert stats["pending"] == 1 and stats["by_desk_setup"][0]["trades"] == 1
        assert c.get("/api/journal").json() == []
