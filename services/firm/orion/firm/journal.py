"""The trade journal: after each session the Journal agent writes a post-mortem for
every closed paper trade that does not have one yet.

The agent sees the decision (setup, score, features, each agent's verdict, the
risk gate), the fill and the exit, and returns a structured entry: a grade, a
short summary, whether the entry and the exit were well timed, and one lesson.
Deterministic statistics (expectancy by desk and setup) are computed from the
positions themselves, not by the agent.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, text

from orion.config.snapshot import Snapshot
from orion.firm.review import Reviewer

JOURNAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["grade", "summary", "entry_timing", "exit_timing", "lesson", "tags"],
    "properties": {
        "grade": {"type": "string", "enum": ["good", "acceptable", "poor"],
                  "description": "Quality of the decision process, not the P&L: a good trade can lose."},
        "summary": {"type": "string", "description": "Two or three sentences: what was traded and what happened."},
        "entry_timing": {"type": "string", "description": "Was the entry well timed, given the facts? One sentence."},
        "exit_timing": {"type": "string", "description": "Was the exit well timed? One sentence."},
        "lesson": {"type": "string", "description": "One specific, actionable lesson."},
        "tags": {"type": "array", "items": {"type": "string"}, "description": "Up to 4 short tags."},
    },
}


@dataclass
class JournalResult:
    written: int
    failed: int
    skipped_reason: str | None = None


def _pending(engine: Engine, limit: int = 50) -> list[dict[str, Any]]:
    with engine.connect() as c:
        rows = c.execute(
            text(
                """
                select p.id as position_id, p.decision_id, p.desk_key, p.symbol, p.side, p.qty, p.instrument,
                       p.underlying, p.multiplier, p.entry_price, p.exit_price, p.stop, p.target, p.opened_at,
                       p.closed_at, p.exit_reason, p.gross_pnl, p.charges, p.net_pnl,
                       d.setup, d.score, d.score_parts, d.features, d.review, d.gate, d.proposed_qty
                from positions p
                left join decisions d on d.id = p.decision_id
                left join journal_entries j on j.position_id = p.id
                where p.mode = 'live' and p.closed_at is not null and j.id is null
                  and p.exit_reason is distinct from 'partial'
                order by p.closed_at
                limit :limit
                """
            ),
            {"limit": limit},
        ).mappings().all()
    return [dict(r) for r in rows]


def write_journal(engine: Engine, reviewer: Reviewer | None, snap: Snapshot, now: datetime,
                  agent_key: str = "journal") -> JournalResult:
    agent = snap.agents.get(agent_key)
    if reviewer is None:
        return JournalResult(0, 0, "no LLM provider configured")
    if agent is None or not agent.enabled:
        return JournalResult(0, 0, "the Journal agent is disabled")
    exhausted = reviewer._budget_exhausted(snap, agent_key, now)
    if exhausted:
        return JournalResult(0, 0, exhausted)
    written = failed = 0
    for t in _pending(engine):
        held = (t["closed_at"] - t["opened_at"]).total_seconds() / 60
        facts = {
            "desk": t["desk_key"], "instrument": t["instrument"], "contract": t["symbol"],
            "underlying": t["underlying"], "side": t["side"],
            "qty_unit": "lots" if t["instrument"] in ("futures", "options") else "shares",
            "sizing": {
                "proposed_by_scanner": t["proposed_qty"],
                "after_agent_review": int((t["proposed_qty"] or 0) * float((t["review"] or {}).get("multiplier", 1)))
                if t["proposed_qty"] is not None else None,
                "traded_after_risk_gate": t["qty"],
                "note": "Agent reductions are applied before the risk gate; the traded size already includes them.",
            },
            "multiplier": float(t["multiplier"]), "setup": t["setup"], "score": _f(t["score"]),
            "score_parts": t["score_parts"], "setup_features": t["features"],
            "agent_review": (t["review"] or {}).get("steps"), "risk_gate": t["gate"],
            "entry": _f(t["entry_price"]), "stop": _f(t["stop"]), "target": _f(t["target"]),
            "exit": _f(t["exit_price"]), "exit_reason": t["exit_reason"],
            "opened": t["opened_at"].isoformat(), "closed": t["closed_at"].isoformat(), "minutes_held": round(held),
            "gross_pnl_inr": _f(t["gross_pnl"]), "charges_inr": _f(t["charges"]), "net_pnl_inr": _f(t["net_pnl"]),
        }
        user = ("Write the journal entry for this closed paper trade. Judge the decision process, not just the "
                "result.\n\nFacts (JSON):\n" + json.dumps(facts, indent=2, default=str))
        run, data = reviewer._call(snap, agent_key, agent, str(t["decision_id"]) if t["decision_id"] else None,
                                   "journal", user, JOURNAL_SCHEMA, label=f"journaling {t['symbol']}")
        if not data or data.get("grade") not in ("good", "acceptable", "poor"):
            failed += 1
            continue
        with engine.begin() as c:
            c.execute(
                text(
                    """
                    insert into journal_entries (position_id, decision_id, agent_key, run_id, grade, summary,
                      entry_timing, exit_timing, lesson, tags)
                    values (:p, :d, :a, :r, :g, :s, :e, :x, :l, cast(:t as jsonb))
                    on conflict (position_id) do nothing
                    """
                ),
                {"p": t["position_id"], "d": t["decision_id"], "a": agent_key, "r": run.id, "g": data["grade"],
                 "s": str(data.get("summary", ""))[:2000], "e": str(data.get("entry_timing", ""))[:1000],
                 "x": str(data.get("exit_timing", ""))[:1000], "l": str(data.get("lesson", ""))[:1000],
                 "t": json.dumps([str(x) for x in (data.get("tags") or [])][:4])},
            )
        written += 1
    return JournalResult(written, failed)


def _f(v) -> float | None:
    return float(v) if v is not None else None
