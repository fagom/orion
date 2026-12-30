"""The Strategy Researcher: what it may propose, how proposals are judged, the weekly study and the board's answer."""

from datetime import date, datetime, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from orion.api.app import create_app
from orion.config.defaults import default_desks
from orion.config.schema import ResearchConfig
from orion.config.snapshot import load_snapshot
from orion.config.store import Author, ConfigStore, seed_defaults
from orion.data.candles import IST, CandleStore
from orion.firm.ledger import DbLedger
from orion.firm.review import Reviewer
from orion.llm.gateway import FakeAdapter, Gateway, LlmError
from orion.research.researcher import DeskChanged, Researcher, decide, next_study, parse_changes, tunables
from orion.research.validate import ResearchPicker, judge

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=IST)  # Saturday
DESK = default_desks()["index-options"]


def sessions(*nets: float) -> dict[date, list[dict]]:
    d0 = date(2026, 11, 2)
    return {d0 + timedelta(days=i): [{"id": str(i), "symbol": "X", "net_pnl": n, "gross_pnl": n, "charges": 0.0}]
            if n else [] for i, n in enumerate(nets)}


# ------------------------------------------------------------- proposals ---

def test_changes_are_typed_and_bounded():
    assert parse_changes(DESK, [{"setting": "stop_atr", "value": "2.5"}]) == {"stop_atr": 2.5}
    assert parse_changes(DESK, [{"setting": "htf_gate", "value": "on"}]) == {"htf_gate": True}
    with_be = DESK.model_copy(update={"breakeven_at_r": 1.0})
    assert parse_changes(with_be, [{"setting": "breakeven_at_r", "value": "off"}]) == {"breakeven_at_r": None}


@pytest.mark.parametrize("raw", [
    [{"setting": "capital_inr", "value": "9000000"}],  # money is not its to change
    [{"setting": "option_lots", "value": "5"}],
    [{"setting": "stop_atr", "value": "50"}],  # out of range
    [{"setting": "stop_atr", "value": "wide"}],
    [{"setting": "stop_atr", "value": "on"}],
    [{"setting": "htf_gate", "value": "1.5"}],
    [{"setting": "trail_r", "value": "off"}],  # needs a value
    [{"setting": "htf_gate", "value": "off"}],  # already off
    [],
])
def test_changes_refused(raw):
    with pytest.raises(ValueError):
        parse_changes(DESK, raw)


def test_tunables_show_range_and_value():
    t = tunables(DESK)
    assert t["stop_atr"]["range"] == [0.5, 5] and t["htf_gate"]["now"] == "off"


# ----------------------------------------------------------------- judge ---

def test_judge_passes_a_steady_improvement():
    r = judge(sessions(*[-100, 200] * 20), sessions(*[50, 260] * 20), 30)
    assert r["passed"] and r["split"] and r["current"]["all"]["trades"] == 40


def test_judge_fails_one_that_only_worked_early():
    r = judge(sessions(*[10] * 40), sessions(*[500] * 24, *[-50] * 16), 30)
    assert not r["passed"]
    failed = [c["label"] for c in r["checks"] if not c["ok"]]
    assert "Better in the later sessions" in failed and "Makes money in the later sessions" in failed


def test_judge_fails_one_lucky_trade():
    lucky = [10] * 40
    lucky[5], lucky[35] = 5000, 5000
    r = judge(sessions(*[10] * 40), sessions(*lucky), 30)
    assert [c["label"] for c in r["checks"] if not c["ok"]] == ["Unlikely to be luck"]


def test_judge_needs_trades_on_both_sides():
    r = judge(sessions(*[-100] * 40), sessions(*[0] * 35, *[100] * 5), 30)
    assert not r["enough_trades"] and not r["passed"]
    assert judge({}, {}, 30)["passed"] is False


# ---------------------------------------------------------------- replay ---

@pytest.mark.db
def test_picker_prefers_the_mini(clean_engine):
    ts = pd.DatetimeIndex([datetime(2026, 12, 1, 9, 0, tzinfo=IST)], name="ts")
    bar = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}, index=ts)
    store = CandleStore(clean_engine)
    for s in ("NATURALGAS21JAN27300CE", "NATURALGASM21JAN27300CE"):
        store.upsert(s, "MCX", "1m", bar)
    picker = ResearchPicker(clean_engine, {"NATURALGAS": 1250, "NATURALGASM": 250})
    desk = default_desks()["mcx-options"]
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    assert picker.pick("NATURALGAS", "BUY", 301, now, desk).lot_size == 250
    full = desk.model_copy(update={"option_prefer_mini": False})
    assert picker.pick("NATURALGAS", "BUY", 301, now, full).lot_size == 1250


# ----------------------------------------------------------------- study ---

def proposal(desk="index-options", setting="stop_atr", value="2.5"):
    return {"desk": desk, "title": f"Change {setting}", "rationale": "Because of the evidence.",
            "changes": [{"setting": setting, "value": value}]}


def fake_run(passed=True, enough=True, jobs=None):
    def run(job):
        if jobs is not None:
            jobs.append(job)
        t = {"passed": passed and enough, "enough_trades": enough, "t_stat": 2.0,
             "checks": [{"label": "Better in the later sessions", "ok": passed}]}
        return {"sessions": 40, "left_out": [], "early": {"trades": 25, "net": 100}, "tests": [t] * len(job["variants"])}
    return run


def setup(engine, proposals, run, answer=None):
    store = ConfigStore(engine)
    seed_defaults(store)
    llm = FakeAdapter(lambda m, s, u: answer or {"summary": "Stops are tight.", "proposals": proposals})
    r = Researcher(engine, Reviewer(Gateway({"anthropic": llm}), DbLedger(engine)), run)
    return store, r, llm


def rows(engine):
    with engine.connect() as c:
        return c.execute(text("select * from rs_proposals order by created_at, title")).mappings().all()


@pytest.mark.db
def test_study_records_each_outcome(clean_engine):
    jobs = []
    store, r, llm = setup(clean_engine, [proposal(), proposal(desk="nope"), proposal(value="99")],
                          fake_run(jobs=jobs))
    res = r.study(load_snapshot(store), ResearchConfig(), NOW, "manual")
    assert res.status == "succeeded" and sorted(res.proposals) == ["invalid", "invalid", "pending_approval"]
    assert jobs[-1]["variants"] == [{"stop_atr": 2.5}] and jobs[-1]["last"] == "2026-12-25"
    assert len(llm.calls) == 1 and "past_proposals" in llm.calls[0]["user"]
    assert store.get("desk", "index-options").version == 1  # nothing is applied without approval
    with clean_engine.connect() as c:
        assert c.execute(text("select purpose, status from agent_runs")).one() == ("research", "succeeded")


@pytest.mark.db
@pytest.mark.parametrize("kw,status", [({"passed": False}, "failed_test"), ({"enough": False}, "not_enough_trades")])
def test_study_keeps_failed_ideas_out_of_the_inbox(clean_engine, kw, status):
    store, r, _ = setup(clean_engine, [proposal()], fake_run(**kw))
    assert r.study(load_snapshot(store), ResearchConfig(), NOW, "schedule").proposals == [status]


@pytest.mark.db
def test_study_failures_are_recorded(clean_engine):
    def boom(job):
        raise RuntimeError("no candles")

    store, r, llm = setup(clean_engine, [], boom)
    res = r.study(load_snapshot(store), ResearchConfig(), NOW, "schedule")
    assert res.status == "failed" and "no candles" in res.summary and not llm.calls
    _, r, _ = setup(clean_engine, [], fake_run(), answer=LlmError("out of credit"))
    assert r.study(load_snapshot(store), ResearchConfig(), NOW, "schedule").summary == "out of credit"
    assert Researcher(clean_engine, None).study(load_snapshot(store), ResearchConfig(), NOW, "manual").status == "skipped"


@pytest.mark.db
def test_new_study_replaces_unanswered_proposals_and_restart_closes_runs(clean_engine):
    store, r, _ = setup(clean_engine, [proposal()], fake_run())
    for _ in range(2):
        r.study(load_snapshot(store), ResearchConfig(), NOW, "schedule")
    assert sorted(p["status"] for p in rows(clean_engine)) == ["expired", "pending_approval"]
    with clean_engine.begin() as c:
        c.execute(text("insert into rs_runs (trigger) values ('schedule')"))
    Researcher(clean_engine, None)
    with clean_engine.connect() as c:
        assert c.execute(text("select count(*) from rs_runs where status = 'running'")).scalar_one() == 0


# ---------------------------------------------------------------- answer ---

@pytest.mark.db
def test_approve_saves_the_desk_and_expires_its_siblings(clean_engine):
    store, r, _ = setup(clean_engine, [proposal(), proposal(setting="htf_gate", value="on"),
                                       proposal(desk="mcx-options", setting="htf_gate", value="on")], fake_run())
    r.study(load_snapshot(store), ResearchConfig(), NOW, "manual")
    by = {(p["desk_key"], *p["changes"]): str(p["id"]) for p in rows(clean_engine)}
    assert decide(clean_engine, store, by[("index-options", "stop_atr")], True) == "approved"
    doc = store.get("desk", "index-options")
    assert doc.version == 2 and doc.data["stop_atr"] == 2.5 and doc.data["htf_gate"] is False
    status = {(p["desk_key"], *p["changes"]): p["status"] for p in rows(clean_engine)}
    assert status == {("index-options", "stop_atr"): "approved", ("index-options", "htf_gate"): "expired",
                      ("mcx-options", "htf_gate"): "pending_approval"}
    with pytest.raises(LookupError):
        decide(clean_engine, store, by[("index-options", "stop_atr")], True)


@pytest.mark.db
def test_approve_refused_when_the_desk_changed_since(clean_engine):
    store, r, _ = setup(clean_engine, [proposal()], fake_run())
    r.study(load_snapshot(store), ResearchConfig(), NOW, "manual")
    doc = store.get("desk", "index-options")
    store.save("desk", "index-options", {**doc.data, "trail_r": 0.6}, base_version=1, author=Author("user"))
    with pytest.raises(DeskChanged):
        decide(clean_engine, store, str(rows(clean_engine)[0]["id"]), True)
    assert rows(clean_engine)[0]["status"] == "expired" and store.get("desk", "index-options").data["stop_atr"] is None


@pytest.mark.db
def test_api(clean_engine):
    store, r, _ = setup(clean_engine, [proposal()], fake_run())
    r.study(load_snapshot(store), ResearchConfig(), NOW, "manual")
    with TestClient(create_app(clean_engine, run_firm=False)) as c:
        body = c.get("/api/research").json()
        assert body["runs"][0]["proposals"][0]["status"] == "pending_approval" and not body["running"] and body["next"]
        pid = c.get("/api/research/pending").json()[0]["id"]
        assert c.post(f"/api/research/proposals/{pid}/maybe").status_code == 422
        assert c.post(f"/api/research/proposals/{pid}/reject").json() == {"status": "rejected"}
        assert c.post(f"/api/research/proposals/{pid}/approve").status_code == 404
        assert c.get("/api/research/pending").json() == []
        assert c.post("/api/research/run").status_code == 409


# ----------------------------------------------------------------- setup ---

def test_next_study():
    assert next_study(ResearchConfig(), NOW - timedelta(minutes=1)) == NOW
    assert next_study(ResearchConfig(), NOW) == NOW + timedelta(days=7)


@pytest.mark.db
def test_seed_gives_the_old_placeholder_its_instructions_once(clean_engine):
    from orion.config.defaults import default_agents

    store, sys_ = ConfigStore(clean_engine), Author("system", "seed")
    want = default_agents()["strategy-researcher"].model_dump(mode="json")
    store.create("agent", "strategy-researcher", {**want, "instructions": "old"}, sys_)
    seed_defaults(store)
    doc = store.get("agent", "strategy-researcher")
    assert doc.version == 2 and doc.data == want
    store.save("agent", "strategy-researcher", {**want, "instructions": "mine"}, base_version=2, author=Author("user"))
    seed_defaults(store)
    assert store.get("agent", "strategy-researcher").data["instructions"] == "mine"


@pytest.mark.db
def test_versions_with_removed_settings_still_load_and_restore(clean_engine):
    store = ConfigStore(clean_engine)
    seed_defaults(store)
    with clean_engine.begin() as c:
        c.execute(text("update config_versions set data = data || '{\"fill_mode\": \"bar_close\"}' where entity_id = "
                       "(select id from config_entities where kind = 'paper')"))
    doc = store.get("paper")
    assert "fill_mode" not in doc.data
    store.save("paper", "default", {**doc.data, "square_off_time": "15:10"}, base_version=1, author=Author("user"))
    assert store.restore("paper", "default", 1, base_version=2, author=Author("user")).version == 3
