"""The intraday review hierarchy: how the firm's agents judge a candidate.

    candidate (score ≥ threshold)
      → desk analyst (the desk's `analyst_agent`)          approve / reject / reduce
      → CIO, only on escalation (score in the grey zone,   approve / reject / reduce
        or the day's loss past the trigger)
      → [risk gate: deterministic, outside this module, final]
      → risk officer explains any gate block/reduction (advisory, never decides)

Agents can only remove or shrink a deterministic proposal. The verdict that
comes back is validated against the agent's configured authority; an agent
can never increase size, and an agent without approve authority cannot pass
a trade. Budget hard stops and failure policy fall back to the deterministic
strict threshold or to no trade, as configured.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from orion.quant.setups import DESCRIPTIONS as SETUP_DESCRIPTIONS
from orion.config.schema import AgentConfig
from orion.config.snapshot import Snapshot
from orion.firm.ledger import AgentRunRow
from orion.llm.gateway import Gateway, LlmError, Usage, cost_usd
from orion.quant.setups import Candidate


class Verdict(BaseModel):
    action: Literal["approve", "reject", "reduce"]
    size_multiplier: float = Field(ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    reasons: list[str] = Field(min_length=1, max_length=5)
    risks: list[str] = Field(max_length=5)


VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action", "size_multiplier", "confidence", "reasons", "risks"],
    "properties": {
        "action": {"type": "string", "enum": ["approve", "reject", "reduce"]},
        "size_multiplier": {
            "type": "number",
            "description": "1.0 for approve, 0.0 for reject, between 0 and 1 for reduce.",
        },
        "confidence": {"type": "number", "description": "0 to 1."},
        "reasons": {"type": "array", "items": {"type": "string"}, "description": "1 to 5 short reasons."},
        "risks": {"type": "array", "items": {"type": "string"}, "description": "Up to 5 risks to watch."},
    },
}

#: For a proposal of one share or lot: any reduction would round to no trade, so "reduce" is not offered and the
#: agent must say what it means (take the trade or skip it).
WHOLE_VERDICT_SCHEMA: dict[str, Any] = {
    **VERDICT_SCHEMA,
    "properties": {
        **VERDICT_SCHEMA["properties"],
        "action": {"type": "string", "enum": ["approve", "reject"]},
        "size_multiplier": {"type": "number", "description": "1.0 for approve, 0.0 for reject."},
    },
}

NOTE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "flags"],
    "properties": {
        "summary": {"type": "string", "description": "Two or three sentences in plain language."},
        "flags": {"type": "array", "items": {"type": "string"}, "description": "Anomalies worth the CIO's attention."},
    },
}

STRIKE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action", "symbol", "confidence", "reasons"],
    "properties": {
        "action": {"type": "string", "enum": ["buy", "skip"]},
        "symbol": {"type": "string", "description": "One symbol from the eligible rows when buying; empty to skip."},
        "confidence": {"type": "number", "description": "0 to 1."},
        "reasons": {"type": "array", "items": {"type": "string"}, "description": "1 to 4 short reasons with numbers."},
    },
}


class StrikeChoice(BaseModel):
    action: Literal["buy", "skip"]
    symbol: str = ""
    confidence: float = Field(ge=0, le=1)
    reasons: list[str] = Field(min_length=1, max_length=5)


VERDICT_RULES = """
Answer with one verdict:
- action "approve" with size_multiplier 1.0 to take the trade at the proposed size;
- action "reduce" with size_multiplier between 0.1 and 0.9 to take it smaller;
- action "reject" with size_multiplier 0.0 to skip it.
You cannot increase size, move the stop or target, or propose a different trade. The deterministic risk gate
runs after you and has the final say. Sizes round down to whole units (shares or lots): if the proposal is a
single lot, any reduction means no trade, so approve it or reject it. Keep reasons short and specific to the
evidence given."""


@dataclass
class ReviewStep:
    agent_key: str | None
    purpose: str
    outcome: str  # approve | reject | reduce | skipped | error | deterministic
    multiplier: float
    note: str
    run_id: str | None = None


@dataclass
class ReviewOutcome:
    approved: bool
    multiplier: float
    mode: Literal["agents", "deterministic", "deterministic_strict", "halted"]
    steps: list[ReviewStep] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "multiplier": self.multiplier,
            "mode": self.mode,
            "steps": [s.__dict__ for s in self.steps],
        }


@dataclass(frozen=True)
class ReviewContext:
    candidate: Candidate
    desk_key: str
    score: dict[str, float]
    regime: dict[str, Any]
    htf_alignment: float
    proposed_qty: int
    recent_bars: list[dict[str, Any]]
    day_pnl: float
    open_positions: int
    capital: float
    now: datetime
    instrument: str = "equity"
    multiplier: float = 1.0
    contract_expiry: date | None = None


def _month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


class Reviewer:
    def __init__(self, gateway: Gateway, ledger, on_activity=None):
        self.gateway = gateway
        self.ledger = ledger
        # on_activity(agent_key, text | None): what an agent is doing right now (for the live dashboard)
        self.on_activity = on_activity

    # ------------------------------------------------------------------ main
    def review(self, snap: Snapshot, ctx: ReviewContext, decision_id: str) -> ReviewOutcome:
        sc = snap.scoring
        score = ctx.score["total"]
        strict_ok = score >= sc.strict_threshold

        desk = snap.desks[ctx.desk_key]
        analyst_key = desk.analyst_agent
        analyst = snap.agents.get(analyst_key) if analyst_key else None

        if not sc.use_agents or analyst is None or not analyst.enabled:
            why = "agent review is off" if not sc.use_agents else "desk has no enabled analyst"
            return self._deterministic(strict_ok, "deterministic", f"Deterministic: {why}; strict threshold "
                                       f"{sc.strict_threshold} {'met' if strict_ok else 'not met'}")

        exhausted = self._budget_exhausted(snap, analyst_key, ctx.now)
        if exhausted:
            if snap.firm.budget_exhausted_mode == "halt":
                return ReviewOutcome(False, 0.0, "halted", [ReviewStep(None, "budget", "reject", 0.0, exhausted)])
            return self._deterministic(strict_ok, "deterministic_strict", f"{exhausted}; strict threshold "
                                       f"{sc.strict_threshold} {'met' if strict_ok else 'not met'}")

        steps: list[ReviewStep] = []
        first = self._run_verdict(snap, analyst_key, analyst, ctx, decision_id, "review")
        steps.append(first)
        if first.outcome == "error":
            return self._on_error(snap, strict_ok, steps)
        if first.outcome == "reject":
            return ReviewOutcome(False, 0.0, "agents", steps)
        multiplier = first.multiplier

        escalate, why = self._should_escalate(snap, ctx)
        if escalate:
            cio_key, cio = self._find_cio(snap)
            if cio is None:
                steps.append(ReviewStep(None, "escalation", "skipped", multiplier, f"{why}, but no enabled CIO"))
            elif self._budget_exhausted(snap, cio_key, ctx.now):
                steps.append(ReviewStep(cio_key, "escalation", "skipped", multiplier, f"{why}; CIO budget exhausted"))
            else:
                second = self._run_verdict(snap, cio_key, cio, ctx, decision_id, "escalation",
                                           escalation_reason=why, prior=first)
                steps.append(second)
                if second.outcome == "error":
                    return self._on_error(snap, strict_ok, steps)
                if second.outcome == "reject":
                    return ReviewOutcome(False, 0.0, "agents", steps)
                multiplier = min(multiplier, second.multiplier)

        return ReviewOutcome(True, multiplier, "agents", steps)

    def explain_gate(self, snap: Snapshot, ctx: ReviewContext, decision_id: str, gate: dict[str, Any]) -> ReviewStep | None:
        """Risk officer's plain-language note on a gate block or reduction. Advisory only."""
        found = next(((k, a) for k, a in snap.agents.items() if a.role == "risk_officer" and a.enabled), None)
        if found is None or not snap.scoring.use_agents:
            return None
        key, agent = found
        if self._budget_exhausted(snap, key, ctx.now):
            return None
        user = (
            "The deterministic risk gate intervened on this candidate. Explain why in plain language for the "
            "board, and flag anything unusual.\n\n" + self._facts(ctx) + "\n\nRisk gate result:\n"
            + json.dumps(gate, indent=2)
        )
        run, data = self._call(snap, key, agent, decision_id, "risk_note", user, NOTE_SCHEMA,
                               label=f"explaining the risk gate on {ctx.candidate.symbol}")
        if data is None:
            return ReviewStep(key, "risk_note", "error", 1.0, run.error or "failed", run.id)
        return ReviewStep(key, "risk_note", "note", 1.0, str(data.get("summary", "")), run.id)

    def review_signal(self, snap: Snapshot, agent_key: str, facts: dict[str, Any], label: str = "",
                      decision_id: str | None = None) -> ReviewStep | None:
        """One agent's verdict on a signal from a desk outside the intraday engine (e.g. crypto). None when the agent is
        missing, disabled, agents are off or its budget is spent: the caller then follows its rule alone."""
        agent = snap.agents.get(agent_key)
        if agent is None or not agent.enabled or not snap.scoring.use_agents:
            return None
        if self._budget_exhausted(snap, agent_key, datetime.now().astimezone()):
            return None
        user = ("Review this signal. You may approve, reduce or reject it.\n\nFacts (JSON):\n"
                + json.dumps(facts, indent=2, default=str))
        run, data = self._call(snap, agent_key, agent, decision_id, "review", user, VERDICT_SCHEMA, label=label)
        if data is None:
            return ReviewStep(agent_key, "review", "error", 0.0, run.error or "failed", run.id)
        try:
            v = Verdict.model_validate(data)
        except ValidationError as e:
            return ReviewStep(agent_key, "review", "error", 0.0, f"Invalid verdict: {e.errors()[0]['msg']}", run.id)
        outcome, mult, note = self._apply_authority(agent, v)
        return ReviewStep(agent_key, "review", outcome, mult, note, run.id)

    def select_option(self, snap: Snapshot, signal: dict[str, Any], table: str, eligible: set[str],
                      now: datetime) -> tuple[ReviewStep | None, StrikeChoice | None]:
        """The Options Strategist picks a contract from the eligible rows, or skips. Returns (None, None) when the
        strategist is unavailable (no agent, agents off, budget exhausted): the caller falls back to the rule."""
        found = next(((k, a) for k, a in snap.agents.items() if a.role == "options_strategist" and a.enabled), None)
        if found is None or not snap.scoring.use_agents:
            return None, None
        key, agent = found
        if self._budget_exhausted(snap, key, now):
            return None, None
        user = ("Choose the option to buy for this signal, or skip.\n\nSignal:\n" + json.dumps(signal, default=str, indent=1)
                + "\n\nCandidate contracts:\n" + table)
        run, data = self._call(snap, key, agent, None, "strike_selection", user, STRIKE_SCHEMA,
                               label=f"choosing a {signal.get('option_type')} on {signal.get('underlying')}")
        if data is None:
            return ReviewStep(key, "strike_selection", "error", 0.0, run.error or "failed", run.id), None
        try:
            choice = StrikeChoice.model_validate(data)
        except ValidationError as e:
            return ReviewStep(key, "strike_selection", "error", 0.0, f"Invalid answer: {e.errors()[0]['msg']}",
                              run.id), None
        note = "; ".join(choice.reasons)
        if choice.action == "skip":
            return ReviewStep(key, "strike_selection", "reject", 0.0, note, run.id), choice
        if choice.symbol not in eligible:
            return ReviewStep(key, "strike_selection", "error", 0.0,
                              f"Picked {choice.symbol or 'nothing'}, which is not an eligible row", run.id), None
        return ReviewStep(key, "strike_selection", "approve", 1.0, f"{choice.symbol}: {note}", run.id), choice

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _deterministic(strict_ok: bool, mode: str, note: str) -> ReviewOutcome:
        return ReviewOutcome(strict_ok, 1.0 if strict_ok else 0.0, mode,  # type: ignore[arg-type]
                             [ReviewStep(None, "deterministic", "approve" if strict_ok else "reject",
                                         1.0 if strict_ok else 0.0, note)])

    def _on_error(self, snap: Snapshot, strict_ok: bool, steps: list[ReviewStep]) -> ReviewOutcome:
        if snap.scoring.on_agent_error == "deterministic_strict":
            steps.append(ReviewStep(None, "deterministic", "approve" if strict_ok else "reject",
                                    1.0 if strict_ok else 0.0, "Agent failed; fell back to the strict threshold"))
            return ReviewOutcome(strict_ok, 1.0 if strict_ok else 0.0, "deterministic_strict", steps)
        steps.append(ReviewStep(None, "deterministic", "reject", 0.0, "Agent failed; policy is to skip the trade"))
        return ReviewOutcome(False, 0.0, "agents", steps)

    @staticmethod
    def _should_escalate(snap: Snapshot, ctx: ReviewContext) -> tuple[bool, str]:
        sc = snap.scoring
        score = ctx.score["total"]
        if abs(score - sc.score_threshold) <= sc.cio_grey_zone:
            return True, f"Score {score} is within {sc.cio_grey_zone} of the threshold {sc.score_threshold}"
        trigger = ctx.capital * sc.cio_drawdown_trigger_pct / 100
        if sc.cio_drawdown_trigger_pct > 0 and ctx.day_pnl <= -trigger:
            return True, f"Day P&L {ctx.day_pnl:,.0f} is past the escalation trigger (-{trigger:,.0f})"
        return False, ""

    @staticmethod
    def _find_cio(snap: Snapshot) -> tuple[str | None, AgentConfig | None]:
        for k, a in snap.agents.items():
            if a.role == "cio" and a.enabled:
                return k, a
        return None, None

    def _budget_exhausted(self, snap: Snapshot, agent_key: str, now: datetime) -> str | None:
        start = _month_start(now)
        firm_spent = self.ledger.month_spend(start)
        if snap.firm.llm_monthly_budget_usd > 0 and firm_spent >= snap.firm.llm_monthly_budget_usd:
            return f"Firm LLM budget exhausted (${firm_spent:.2f} of ${snap.firm.llm_monthly_budget_usd:.2f})"
        agent = snap.agents[agent_key]
        spent = self.ledger.month_spend(start, agent_key)
        if agent.llm_budget_monthly_usd > 0 and spent >= agent.llm_budget_monthly_usd:
            return f"{agent.name}'s LLM budget exhausted (${spent:.2f} of ${agent.llm_budget_monthly_usd:.2f})"
        return None

    def _run_verdict(self, snap: Snapshot, key: str, agent: AgentConfig, ctx: ReviewContext, decision_id: str,
                     purpose: str, *, escalation_reason: str | None = None,
                     prior: ReviewStep | None = None) -> ReviewStep:
        user = "Review this intraday candidate.\n\n" + self._facts(ctx)
        if escalation_reason:
            user += f"\n\nYou are consulted because: {escalation_reason}."
        if prior:
            user += (f"\nThe desk analyst's verdict: {prior.outcome} at size x{prior.multiplier:.2f}. "
                     f"Notes: {prior.note}")
        whole = ctx.proposed_qty <= 1
        if whole:
            unit = "lot" if ctx.instrument in ("futures", "options") else "share"
            user += (f"\n\nThe proposal is a single {unit}, which cannot be reduced: answer approve or reject. "
                     "If a risk worries you enough that you would cut the size, decide whether it is worth taking "
                     "at full size; if not, reject.")
        verb = "reviewing" if purpose == "review" else "deciding an escalation on"
        run, data = self._call(snap, key, agent, decision_id, purpose, user,
                               WHOLE_VERDICT_SCHEMA if whole else VERDICT_SCHEMA,
                               label=f"{verb} {ctx.candidate.side} {ctx.candidate.symbol}")
        if data is None:
            return ReviewStep(key, purpose, "error", 0.0, run.error or "failed", run.id)
        try:
            v = Verdict.model_validate(data)
        except ValidationError as e:
            return ReviewStep(key, purpose, "error", 0.0, f"Invalid verdict: {e.errors()[0]['msg']}", run.id)
        if whole and v.action == "reduce":  # the schema forbids it: an off-schema answer counts as a labelled reject
            return ReviewStep(key, purpose, "reject", 0.0, "(answered reduce on a single unit, which cannot be "
                                                           f"reduced; treated as reject) {'; '.join(v.reasons)}", run.id)
        outcome, mult, note = self._apply_authority(agent, v)
        return ReviewStep(key, purpose, outcome, mult, note, run.id)

    @staticmethod
    def _apply_authority(agent: AgentConfig, v: Verdict) -> tuple[str, float, str]:
        note = "; ".join(v.reasons)
        if v.action == "reject":
            if agent.can_reject:
                return "reject", 0.0, note
            return "approve", 1.0, f"(advisory reject; {agent.name} lacks reject authority) {note}"
        if v.action == "reduce":
            if not agent.can_reduce:
                return "reject", 0.0, f"(wanted to reduce but lacks reduce authority) {note}"
            floor = 1 - agent.max_reduce_pct / 100
            mult = min(1.0, max(v.size_multiplier, floor))
            if mult >= 1.0:
                return ("approve", 1.0, note) if agent.can_approve else ("reject", 0.0, note)
            return "reduce", round(mult, 3), note
        if not agent.can_approve:
            return "reject", 0.0, f"(cannot approve; {agent.name} lacks approve authority) {note}"
        return "approve", 1.0, note

    def _call(self, snap: Snapshot, key: str, agent: AgentConfig, decision_id: str | None, purpose: str, user: str,
              schema: dict[str, Any], label: str = "") -> tuple[AgentRunRow, dict[str, Any] | None]:
        system = f"{agent.instructions.strip()}\n{VERDICT_RULES if schema in (VERDICT_SCHEMA, WHOLE_VERDICT_SCHEMA) else ''}".strip()
        run = AgentRunRow(id=str(uuid.uuid4()), decision_id=decision_id, agent_key=key,
                          agent_version=snap.versions.get(f"agent/{key}", 0), role=agent.role, purpose=purpose,
                          provider=agent.provider, model=agent.model)
        started = time.monotonic()
        data: dict[str, Any] | None = None
        usage = Usage()
        if self.on_activity:
            self.on_activity(key, label or purpose)
        try:
            res = self.gateway.complete_json(
                agent.provider, model=agent.model, system=system, user=user, schema=schema,
                effort=agent.effort, max_tokens=agent.max_output_tokens,
            )
            data, usage, run.model, run.status = res.data, res.usage, res.model, "succeeded"
            run.verdict = data
        except LlmError as e:
            usage, run.status, run.error = e.usage, "failed", str(e)
        finally:
            if self.on_activity:
                self.on_activity(key, None)
        run.latency_ms = int((time.monotonic() - started) * 1000)
        run.input_tokens, run.output_tokens = usage.input_tokens, usage.output_tokens
        run.cache_read_tokens, run.cache_write_tokens = usage.cache_read_tokens, usage.cache_write_tokens
        run.cost_usd = cost_usd(agent.model, usage)
        self.ledger.save_agent_run(run)
        return run, data

    @staticmethod
    def _facts(ctx: ReviewContext) -> str:
        c = ctx.candidate
        r_mult = abs(c.target - c.entry) / c.risk_per_share if c.risk_per_share else 0
        facts = {
            "symbol": f"{c.exchange}:{c.symbol}",
            "time": ctx.now.strftime("%Y-%m-%d %H:%M IST"),
            "setup": c.setup,
            "setup_definition": SETUP_DESCRIPTIONS.get(c.setup, ""),
            "side": c.side,
            "entry": c.entry,
            "stop": c.stop,
            "target": c.target,
            "reward_to_risk": round(r_mult, 2),
            "instrument": ctx.instrument,
            "proposed_qty": ctx.proposed_qty,
            "qty_unit": "lots" if ctx.instrument in ("futures", "options") else "shares",
            "risk_inr": round(ctx.proposed_qty * c.risk_per_share * ctx.multiplier, 2),
            "notional_inr": round(ctx.proposed_qty * c.entry * ctx.multiplier, 2),
            "score": ctx.score,
            "setup_features": c.features,
            "regime": ctx.regime,
            "higher_timeframe_alignment": ctx.htf_alignment,
            "book": {"day_pnl_inr": round(ctx.day_pnl, 2), "open_positions": ctx.open_positions,
                     "capital_inr": ctx.capital},
            "recent_bars_oldest_first": ctx.recent_bars,
        }
        if ctx.instrument == "options":
            f = c.features
            facts["option"] = {
                "bought": f"{f.get('option_type')} {f.get('strike')} expiring {f.get('expiry')}",
                "days_to_expiry": f.get("days_to_expiry"), "delta": f.get("delta"), "lot_size": ctx.multiplier,
                "premium": c.entry, "premium_stop": c.stop, "premium_target": c.target,
                "max_loss_inr_if_premium_goes_to_zero": round(ctx.proposed_qty * c.entry * ctx.multiplier, 2),
                "index_signal": {"side": f.get("index_side"), "entry": f.get("index_entry"),
                                 "stop": f.get("index_stop"), "target": f.get("index_target")},
            }
            if f.get("chain"):  # chosen from the live chain by the Options Strategist (or its rule)
                facts["option"]["chain_metrics"] = f["chain"]
            if (f.get("chain_context") or {}).get("available"):  # OI walls, PCR, max pain, IV of the whole chain
                facts["option"]["chain_context"] = f["chain_context"]
        if ctx.instrument == "futures":
            facts["contract"] = {"multiplier_inr_per_point_per_lot": ctx.multiplier,
                                 "expiry": ctx.contract_expiry.isoformat() if ctx.contract_expiry else None,
                                 "days_to_expiry": (ctx.contract_expiry - ctx.now.date()).days
                                 if ctx.contract_expiry else None}
        return "Facts (JSON):\n" + json.dumps(facts, indent=2, default=str)
