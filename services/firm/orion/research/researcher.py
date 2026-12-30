"""The Strategy Researcher: once a week it studies how each options desk has traded and proposes small changes to
when it enters and how it exits. Every proposal is replayed on recorded sessions against the desk as it is
(orion.research.validate). Those that pass wait for the board's approval; nothing is applied without it.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Engine, text

from orion.config.schema import DeskConfig, ResearchConfig
from orion.config.snapshot import Snapshot
from orion.config.store import Author, ConfigStore, VersionConflict
from orion.firm.review import Reviewer
from orion.research.validate import TUNABLE_FIELDS

log = logging.getLogger("orion.research")

JOB_TIMEOUT_S = 45 * 60

PROPOSAL_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["summary", "proposals"],
    "properties": {
        "summary": {"type": "string", "description": "What the evidence shows across the desks, in 2-4 sentences."},
        "proposals": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["desk", "title", "rationale", "changes"],
            "properties": {
                "desk": {"type": "string", "description": "The desk key."},
                "title": {"type": "string", "description": "The change in under 10 plain words."},
                "rationale": {"type": "string", "description": "Two or three sentences citing the evidence."},
                "changes": {"type": "array", "description": "One setting, or two that only make sense together.",
                            "items": {
                                "type": "object", "additionalProperties": False, "required": ["setting", "value"],
                                "properties": {
                                    "setting": {"type": "string", "enum": list(TUNABLE_FIELDS)},
                                    "value": {"type": "string", "description": "A number, \"on\" or \"off\"."},
                                }}},
            }}},
    },
}

#: (job) -> result, see validate.run_job
RunJob = Callable[[dict[str, Any]], dict[str, Any]]


class DeskChanged(RuntimeError):
    pass


def run_in_subprocess(job: dict[str, Any]) -> dict[str, Any]:
    done = subprocess.run([sys.executable, "-m", "orion.research.validate"], input=json.dumps(job), text=True,
                          capture_output=True, timeout=JOB_TIMEOUT_S, cwd=Path(__file__).resolve().parents[2])
    if done.returncode != 0:
        tail = done.stderr.strip().splitlines()[-1:] or [f"exit code {done.returncode}"]
        raise RuntimeError(f"The replay failed: {tail[0][:300]}")
    return json.loads(done.stdout)


def parse_changes(desk: DeskConfig, raw: list[dict[str, str]]) -> dict[str, Any]:
    """The agent's changes as typed desk settings. Raises ValueError with a plain reason."""
    if not 1 <= len(raw) <= 2:
        raise ValueError("a proposal changes one or two settings")
    changes: dict[str, Any] = {}
    for c in raw:
        name, value = c["setting"], str(c["value"]).strip().lower()
        if name not in TUNABLE_FIELDS:
            raise ValueError(f"{name} is not a setting the researcher may change")
        toggle = isinstance(getattr(desk, name), bool)
        if value in ("on", "off", "true", "false"):
            on = value in ("on", "true")
            if not toggle and on:
                raise ValueError(f"{name} needs a number")
            changes[name] = on if toggle else None
        elif toggle:
            raise ValueError(f"{name} is on or off")
        else:
            try:
                changes[name] = float(value)
            except ValueError:
                raise ValueError(f"{name}: '{value}' is not a number") from None
    try:
        new = DeskConfig.model_validate({**desk.model_dump(), **changes})
    except ValidationError as e:
        err = e.errors()[0]
        raise ValueError(f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}") from None
    changes = {k: getattr(new, k) for k in changes if getattr(new, k) != getattr(desk, k)}
    if not changes:
        raise ValueError("the desk already has these settings")
    return changes


def tunables(desk: DeskConfig) -> dict[str, Any]:
    """The settings the researcher may change, with their meaning, allowed range and today's value."""
    props = DeskConfig.model_json_schema()["properties"]
    out = {}
    for name in TUNABLE_FIELDS:
        p = props[name]
        num = next((o for o in p.get("anyOf", [p]) if o.get("type") in ("number", "integer")), {})
        value = getattr(desk, name)
        row = {"now": ("on" if value else "off") if isinstance(value, bool) else "off" if value is None else value,
               "meaning": f"{p.get('title') or name}. {p.get('description', '')}".strip()}
        if num:
            row["range"] = [num.get("minimum"), num.get("maximum")]
        out[name] = row
    return out


@dataclass
class StudyResult:
    run_id: str
    status: str
    summary: str
    proposals: list[str] = field(default_factory=list)  # their statuses


class Researcher:
    def __init__(self, engine: Engine, reviewer: Reviewer | None, run_job: RunJob = run_in_subprocess,
                 lot_sizes: Callable[[DeskConfig], dict[str, float]] | None = None):
        self.engine = engine
        self.reviewer = reviewer
        self.run_job = run_job
        self.lot_sizes = lot_sizes or (lambda desk: {})
        with engine.begin() as c:  # a study cut short by a restart can never finish
            c.execute(text("update rs_runs set status = 'failed', finished_at = now(), "
                           "summary = 'Stopped by a restart' where status = 'running'"))

    # ----------------------------------------------------------------- study
    def study(self, snap: Snapshot, cfg: ResearchConfig, now: datetime, trigger: str) -> StudyResult:
        with self.engine.begin() as c:
            run_id = str(c.execute(text("insert into rs_runs (trigger) values (:t) returning id"),
                                   {"t": trigger}).scalar_one())
        evidence: dict[str, Any] = {}
        try:
            return self._study(run_id, snap, cfg, now, evidence)
        except Exception as e:
            log.exception("Strategy research failed")
            return self._finish(run_id, "failed", f"{type(e).__name__}: {e}"[:500], evidence)

    def _study(self, run_id: str, snap: Snapshot, cfg: ResearchConfig, now: datetime,
               evidence: dict[str, Any]) -> StudyResult:
        key, agent = next(((k, a) for k, a in snap.agents.items() if a.role == "strategy_researcher" and a.enabled),
                          (None, None))
        if agent is None or key is None:
            return self._finish(run_id, "skipped", "The Strategy Researcher is disabled", evidence)
        if self.reviewer is None:
            return self._finish(run_id, "skipped", "No LLM provider is configured", evidence)
        exhausted = self.reviewer._budget_exhausted(snap, key, now)
        if exhausted:
            return self._finish(run_id, "skipped", exhausted, evidence)
        desks = {k: d for k, d in snap.desks.items() if d.enabled and d.book == "intraday"
                 and d.instrument == "options"}
        if not desks:
            return self._finish(run_id, "skipped", "No options desk is enabled", evidence)

        self.reviewer.on_activity and self.reviewer.on_activity(key, "replaying each desk's recent sessions")
        try:
            jobs = {k: self._job(snap, k, cfg, now) for k in desks}
            for k in desks:
                evidence[k] = self.run_job(jobs[k])
                evidence[k].pop("tests", None)
            ready = {k: d for k, d in desks.items() if evidence[k]["early"]["trades"] > 0}
            if not ready:
                return self._finish(run_id, "skipped", "No desk has replayed trades to study yet", evidence)
            facts = {"desks": {k: self._facts(snap, k, evidence[k]) for k in ready},
                     "past_proposals": self._past()}
            run, data = self.reviewer._call(
                snap, key, agent, None, "research",
                f"Propose up to {cfg.max_proposals} changes across these desks to test.\n\nFacts (JSON):\n" + json.dumps(facts, indent=1, default=str),
                PROPOSAL_SCHEMA, label="studying the desks")
            with self.engine.begin() as c:
                c.execute(text("update rs_runs set agent_run_id = :a where id = :i"), {"a": run.id, "i": run_id})
            if data is None:
                return self._finish(run_id, "failed", run.error or "The agent gave no answer", evidence)
            self.reviewer.on_activity and self.reviewer.on_activity(key, "testing its proposals")
            statuses = self._test(run_id, snap, ready, jobs, list(data.get("proposals") or [])[:cfg.max_proposals])
        finally:
            self.reviewer.on_activity and self.reviewer.on_activity(key, None)
        return self._finish(run_id, "succeeded", str(data.get("summary", ""))[:2000], evidence, statuses)

    def _job(self, snap: Snapshot, desk_key: str, cfg: ResearchConfig, now: datetime) -> dict[str, Any]:
        last = now.date() - timedelta(days=1)
        first = last - timedelta(days=round(cfg.lookback_sessions * 7 / 5))
        return {"desk_key": desk_key, "first": first.isoformat(), "last": last.isoformat(),
                "min_trades": cfg.min_trades, "lots": self.lot_sizes(snap.desks[desk_key]), "variants": []}

    def _facts(self, snap: Snapshot, desk_key: str, ev: dict[str, Any]) -> dict[str, Any]:
        with self.engine.connect() as c:
            live = c.execute(text("""
                select count(*) as trades, coalesce(sum(net_pnl), 0)::float as net,
                       count(*) filter (where net_pnl > 0) as wins
                from positions where mode = 'live' and desk_key = :d and closed_at is not null"""),
                {"d": desk_key}).mappings().one()
            lessons = c.execute(text("""
                select j.grade, j.lesson, p.exit_reason, p.net_pnl::float as net from journal_entries j
                join positions p on p.id = j.position_id
                where p.desk_key = :d order by p.closed_at desc limit 15"""), {"d": desk_key}).mappings().all()
        desk = snap.desks[desk_key]
        return {"name": desk.name, "watchlist": desk.watchlist, "timeframe": desk.timeframe, "setups": desk.setups,
                "settings": tunables(desk), "replay": ev["early"], "live_trades": dict(live),
                "journal": [dict(r) for r in lessons]}

    def _past(self) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            rows = c.execute(text("select created_at::date as day, desk_key as desk, changes, status "
                                  "from rs_proposals order by created_at desc limit 20")).mappings().all()
        return [dict(r) for r in rows]

    def _test(self, run_id: str, snap: Snapshot, desks: dict[str, DeskConfig], jobs: dict[str, dict],
              proposals: list[dict[str, Any]]) -> list[str]:
        rows: list[dict[str, Any]] = []
        for p in proposals:
            row = {"desk": str(p.get("desk")), "title": str(p.get("title", ""))[:200],
                   "why": str(p.get("rationale", ""))[:2000], "changes": {}, "test": {}, "status": "invalid",
                   "reason": None}
            rows.append(row)
            if row["desk"] not in desks:
                row["reason"] = "Not one of the desks studied"
                continue
            try:
                row["changes"] = parse_changes(desks[row["desk"]], p.get("changes") or [])
                if any(r is not row and (r["desk"], r["changes"]) == (row["desk"], row["changes"]) for r in rows):
                    raise ValueError("the same change is proposed twice")
                row["status"] = "to_test"
            except ValueError as e:
                row["reason"] = str(e)[:500]
        for k in desks:
            mine = [r for r in rows if r["desk"] == k and r["status"] == "to_test"]
            if not mine:
                continue
            tests = self.run_job({**jobs[k], "variants": [r["changes"] for r in mine]})["tests"]
            for r, t in zip(mine, tests, strict=True):
                r["test"] = t
                if not t["enough_trades"]:
                    r["status"] = "not_enough_trades"
                    r["reason"] = f"Fewer than {jobs[k]['min_trades']} trades to judge it on"
                elif not t["passed"]:
                    r["status"] = "failed_test"
                    r["reason"] = "Failed: " + "; ".join(c["label"].lower() for c in t["checks"] if not c["ok"])
                else:
                    r["status"] = "pending_approval"
        with self.engine.begin() as c:
            # Last week's unanswered proposals were tested on older data: this study replaces them.
            c.execute(text("update rs_proposals set status = 'expired', status_reason = 'Replaced by a newer study' "
                           "where status = 'pending_approval'"))
            for r in rows:
                c.execute(text("""
                    insert into rs_proposals (run_id, desk_key, desk_version, title, rationale, changes, test, status,
                                              status_reason)
                    values (:run, :d, :v, :t, :w, cast(:c as jsonb), cast(:x as jsonb), :s, :r)"""),
                    {"run": run_id, "d": r["desk"][:60], "v": snap.versions.get(f"desk/{r['desk']}", 0),
                     "t": r["title"], "w": r["why"], "c": json.dumps(r["changes"]), "x": json.dumps(r["test"]),
                     "s": r["status"], "r": r["reason"]})
        return [r["status"] for r in rows]

    def _finish(self, run_id: str, status: str, summary: str, evidence: dict[str, Any],
                proposals: list[str] | None = None) -> StudyResult:
        with self.engine.begin() as c:
            c.execute(text("update rs_runs set status = :s, summary = :m, evidence = cast(:e as jsonb), "
                           "finished_at = now() where id = :i"),
                      {"s": status, "m": summary, "e": json.dumps(evidence), "i": run_id})
        return StudyResult(run_id, status, summary, proposals or [])


# ------------------------------------------------------------------ decide --

def decide(engine: Engine, store: ConfigStore, proposal_id: str, approve: bool) -> str:
    """The board's answer. Approving saves a new version of the desk, which any earlier version can undo.
    LookupError: nothing pending under that id. DeskChanged: the desk is no longer the one that was tested."""
    with engine.connect() as c:
        p = c.execute(text("select * from rs_proposals where id = cast(:i as uuid) and status = 'pending_approval'"),
                      {"i": proposal_id}).mappings().one_or_none()
    if p is None:
        raise LookupError("No pending proposal with that id")

    def settle(status: str, reason: str | None = None) -> None:
        with engine.begin() as c:
            c.execute(text("update rs_proposals set status = :s, status_reason = :r, decided_at = now() "
                           "where id = :i"), {"s": status, "r": reason, "i": p["id"]})

    if not approve:
        settle("rejected")
        return "rejected"
    changed = "The desk's settings changed after this was tested"
    doc = store.get("desk", p["desk_key"])
    if doc.version != p["desk_version"] or doc.archived:
        settle("expired", changed)
        raise DeskChanged(changed)
    try:
        store.save("desk", p["desk_key"], {**doc.data, **p["changes"]}, base_version=doc.version,
                   author=Author("user", "board"), note=f"Strategy Researcher: {p['title']}")
    except VersionConflict:
        settle("expired", changed)
        raise DeskChanged(changed) from None
    settle("approved")
    with engine.begin() as c:  # tested against settings that no longer apply
        c.execute(text("update rs_proposals set status = 'expired', status_reason = :r "
                       "where status = 'pending_approval' and desk_key = :d"), {"r": changed, "d": p["desk_key"]})
    return "approved"


def next_study(cfg: ResearchConfig, now: datetime) -> datetime:
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    h, m = (int(x) for x in cfg.time.split(":"))
    d: date = now.date() + timedelta(days=(days.index(cfg.day) - now.weekday()) % 7)
    slot = datetime(d.year, d.month, d.day, h, m, tzinfo=now.tzinfo)
    return slot if slot > now else slot + timedelta(days=7)
