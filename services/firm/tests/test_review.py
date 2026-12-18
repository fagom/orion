"""The intraday agent hierarchy, with a scripted LLM (no network, no cost)."""

import pytest

from orion.firm.ledger import MemoryLedger
from orion.firm.review import ReviewContext, Reviewer
from orion.llm.gateway import FakeAdapter, Gateway, LlmError, cost_usd, Usage
from orion.quant.setups import Candidate

from .helpers import at, snapshot

CAND = Candidate("orb", "INFY", "NSE", "BUY", at(9, 30), 1500.0, 1490.0, 1520.0, 70.0, {"atr": 6.0})


def ctx(score_total=80.0, day_pnl=0.0):
    return ReviewContext(CAND, "test-desk", {"total": score_total, "setup": 70, "regime": 100, "htf": 50},
                         {"regime": "trending_up"}, 100.0, 300, [], day_pnl, 0, 1_000_000, at(9, 35))


def verdict(action="approve", mult=1.0, reasons=("clean breakout",)):
    return {"action": action, "size_multiplier": mult, "confidence": 0.7, "reasons": list(reasons), "risks": []}


def reviewer(respond):
    ledger = MemoryLedger()
    adapter = FakeAdapter(respond)
    return Reviewer(Gateway({"anthropic": adapter}), ledger), ledger, adapter


def by_model(**answers):
    """Respond by model: haiku = desk analyst, sonnet = CIO in the default org."""
    def respond(model, system, user):
        return answers["cio" if "sonnet" in model else "analyst"]
    return respond


def test_analyst_approves_and_run_is_recorded():
    r, ledger, adapter = reviewer(by_model(analyst=verdict()))
    out = r.review(snapshot(), ctx(), "d1")
    assert out.approved and out.multiplier == 1.0 and out.mode == "agents"
    assert len(adapter.calls) == 1  # no escalation: score far from the threshold
    run = next(iter(ledger.agent_runs.values()))
    assert run.agent_key == "largecap-analyst" and run.status == "succeeded" and run.purpose == "review"
    assert run.cost_usd == cost_usd("claude-haiku-5-5", Usage(1500, 150)) > 0
    assert "INFY" in adapter.calls[0]["user"] and "cannot increase size" in adapter.calls[0]["system"]


def test_analyst_reject_stops_the_trade():
    r, _, adapter = reviewer(by_model(analyst=verdict("reject", 0.0)))
    out = r.review(snapshot(), ctx(score_total=66), "d1")  # in the grey zone, but rejected first
    assert not out.approved and len(adapter.calls) == 1


def test_reduce_is_clamped_by_max_reduce_authority():
    r, _, _ = reviewer(by_model(analyst=verdict("reduce", 0.1)))
    out = r.review(snapshot(agents={"largecap-analyst": {"max_reduce_pct": 50}}), ctx(), "d1")
    assert out.approved and out.multiplier == 0.5


def test_agent_without_approve_authority_cannot_pass_a_trade():
    r, _, _ = reviewer(by_model(analyst=verdict()))
    out = r.review(snapshot(agents={"largecap-analyst": {"can_approve": False}}), ctx(), "d1")
    assert not out.approved


def test_grey_zone_escalates_to_cio_and_takes_the_smaller_size():
    r, _, adapter = reviewer(by_model(analyst=verdict("reduce", 0.8), cio=verdict("reduce", 0.6)))
    out = r.review(snapshot(), ctx(score_total=67), "d1")  # threshold 65, grey zone 5
    assert out.approved and out.multiplier == 0.6
    assert [s.purpose for s in out.steps] == ["review", "escalation"]
    assert "consulted because" in adapter.calls[1]["user"]


def test_day_drawdown_escalates_everything():
    r, _, adapter = reviewer(by_model(analyst=verdict(), cio=verdict("reject", 0.0)))
    out = r.review(snapshot(), ctx(score_total=90, day_pnl=-15_000), "d1")  # trigger 1% of 10L
    assert not out.approved and len(adapter.calls) == 2


def test_agent_error_follows_policy():
    def boom(model, system, user):
        return LlmError("provider down")
    r, ledger, _ = reviewer(boom)
    assert not r.review(snapshot(), ctx(score_total=90), "d1").approved  # default policy: reject
    out = r.review(snapshot(scoring={"on_agent_error": "deterministic_strict"}), ctx(score_total=85), "d2")
    assert out.approved and out.mode == "deterministic_strict"  # 85 ≥ strict 80
    assert {r.status for r in ledger.agent_runs.values()} == {"failed"}


def test_invalid_verdict_is_an_error():
    r, _, _ = reviewer(by_model(analyst={"action": "buy_more", "size_multiplier": 2}))
    assert not r.review(snapshot(), ctx(), "d1").approved


def test_budget_exhausted_falls_back_to_strict_or_halts():
    r, ledger, adapter = reviewer(by_model(analyst=verdict()))
    snap = snapshot(firm={"llm_monthly_budget_usd": 0.000001})
    r.review(snap, ctx(), "seed")  # spends a little, exhausting the tiny budget
    out = r.review(snap, ctx(score_total=85), "d1")
    assert out.mode == "deterministic_strict" and out.approved and len(adapter.calls) == 1
    halted = r.review(snapshot(firm={"llm_monthly_budget_usd": 0.000001, "budget_exhausted_mode": "halt"}),
                      ctx(score_total=99), "d2")
    assert halted.mode == "halted" and not halted.approved


def test_agents_off_uses_strict_threshold():
    r, _, adapter = reviewer(by_model(analyst=verdict()))
    assert not r.review(snapshot(scoring={"use_agents": False}), ctx(score_total=75), "d1").approved
    assert r.review(snapshot(scoring={"use_agents": False}), ctx(score_total=80), "d2").approved
    assert adapter.calls == []


def test_risk_officer_explains_gate_blocks():
    r, ledger, _ = reviewer(lambda m, s, u: {"summary": "Daily loss limit reached.", "flags": []})
    step = r.explain_gate(snapshot(), ctx(), "d1", {"action": "block", "reasons": ["daily loss"]})
    assert step is not None and step.agent_key == "risk-officer" and "Daily loss" in step.note


def one_lot_ctx(score_total=80.0):
    from dataclasses import replace
    return replace(ctx(score_total), proposed_qty=1, instrument="options")


def test_single_lot_offers_only_approve_or_reject():
    r, _, adapter = reviewer(by_model(analyst=verdict()))
    out = r.review(snapshot(), one_lot_ctx(), "d1")
    assert out.approved and out.multiplier == 1.0
    call = adapter.calls[0]
    assert call["schema"]["properties"]["action"]["enum"] == ["approve", "reject"]
    assert "single lot" in call["user"]
    r, _, adapter = reviewer(by_model(analyst=verdict()))
    r.review(snapshot(), ctx(), "d1")  # 300 shares: reduce stays available
    assert "reduce" in adapter.calls[0]["schema"]["properties"]["action"]["enum"]


def test_off_schema_reduce_on_a_single_lot_is_a_labelled_reject():
    r, _, _ = reviewer(by_model(analyst=verdict("reduce", 0.5)))
    out = r.review(snapshot(), one_lot_ctx(), "d1")
    step = out.steps[0]
    assert not out.approved and step.outcome == "reject" and "treated as reject" in step.note
