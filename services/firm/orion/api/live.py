"""The live view: one time-ordered stream of everything the firm does, and each decision's journey through it.

GET /api/live returns
  * events: scans, scanner proposals, every agent run with its verdict and reasons, risk-gate results, paper fills,
    exits and journal post-mortems, newest first
  * journeys: the window's decisions (hours=0: today's, since midnight IST) as paths through the stations
    scanner -> strategist -> analyst -> cio -> gate -> fill, with where each one ended and why
Read-only; built from the ledger tables, so it works the same for the API process and the runner.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query, Request

from orion.config.snapshot import load_snapshot
from orion.data.candles import IST

from .firm_routes import _rows

STATIONS = ["scanner", "strategist", "analyst", "cio", "gate", "fill"]
PURPOSE_STATION = {"strike_selection": "strategist", "review": "analyst", "escalation": "cio", "sizing": "gate"}
TEXT_FIELDS = ("summary", "note", "thesis", "lesson", "rationale", "explanation")


def _verdict_text(v: dict | None) -> tuple[str | None, list[str], list[str]]:
    """(headline, reasons, risks) from any agent's structured verdict."""
    if not isinstance(v, dict):
        return None, [], []
    reasons = [str(x) for x in (v.get("reasons") or []) if x]
    risks = [str(x) for x in (v.get("risks") or []) if x]
    head = reasons[0] if reasons else next((str(v[k]) for k in TEXT_FIELDS if isinstance(v.get(k), str) and v[k]), None)
    return head, reasons, risks


def journey(d: dict[str, Any]) -> dict[str, Any]:
    """Which stations a decision passed, and where and how it ended."""
    review = d.get("review") or {}
    stations: list[dict[str, Any]] = [{"station": "scanner", "outcome": "propose",
                                       "note": f"score {d['score']:.1f}" if d.get("score") is not None else None}]
    for st in review.get("steps") or []:
        station = PURPOSE_STATION.get(st.get("purpose"))
        if station:
            stations.append({"station": station, "outcome": st.get("outcome"), "note": st.get("note"),
                             "agent_key": st.get("agent_key")})
    gate = d.get("gate") or {}
    if gate and not any(s["station"] == "gate" for s in stations):
        reasons = gate.get("reasons") or []
        stations.append({"station": "gate", "outcome": gate.get("action"), "note": reasons[0] if reasons else None})
    status = d.get("status")
    if status == "filled":
        stations.append({"station": "fill", "outcome": "filled", "note": f"{d.get('final_qty')} @ {d.get('entry')}"})
    result = {"filled": "filled", "vetoed": "vetoed", "blocked": "blocked", "error": "error",
              "expired": "expired"}.get(status, "pending")
    stations.sort(key=lambda s: STATIONS.index(s["station"]))
    return {"id": d["id"], "at": d["created_at"], "desk": d["desk_key"], "symbol": d["symbol"],
            "underlying": d.get("underlying"), "side": (d.get("features") or {}).get("index_side") or d["side"],
            "setup": d["setup"], "instrument": d.get("instrument"), "status": status, "result": result,
            "stations": stations, "end": stations[-1]["station"]}


def build(request: Request, hours: int, limit: int) -> dict[str, Any]:
    snap = load_snapshot(request.app.state.store)
    now = datetime.now(IST)
    # hours=0 means "today": since midnight IST, so a new session starts clean instead of replaying yesterday
    since = now.replace(hour=0, minute=0, second=0, microsecond=0) if hours == 0 else now - timedelta(hours=hours)
    agent_name = {k: a.name for k, a in snap.agents.items()}
    desk_name = {k: d.name for k, d in snap.desks.items()} | {"crypto": "Crypto desk"}
    p = {"since": since, "n": limit}
    events: list[dict[str, Any]] = []

    for s in _rows(request, """
        select id, desk_key, started_at, finished_at, symbols, candidates, error, trace_summary from scan_runs
        where started_at >= :since
          and (candidates > 0 or error is not null or started_at >= now() - interval '2 hours')
        order by started_at desc limit :n""", p):  # quiet scans only while recent, so they don't drown the rest
        events.append({
            "id": f"scan:{s['id']}", "at": s["finished_at"] or s["started_at"], "kind": "scan",
            "actor": f"desk:{s['desk_key']}", "actor_name": desk_name.get(s["desk_key"], s["desk_key"]),
            "desk": s["desk_key"], "outcome": "error" if s["error"] else ("info" if s["candidates"] else "quiet"),
            "title": f"Scanned {s['symbols'] or 0} instruments",
            "text": s["error"] or (f"{s['candidates']} candidate{'s' if s['candidates'] != 1 else ''}"
                                   if s["candidates"] else "nothing set up"),
            "scan_id": s["id"], "items": s.get("trace_summary") or [],
        })

    decisions = _rows(request, """
        select id, created_at, desk_key, symbol, side, setup, score, status, review, gate, features, final_qty,
               entry, instrument, underlying
        from decisions where created_at >= :since and mode = 'live' order by created_at desc limit :n""", p)
    for d in decisions:
        f = d.get("features") or {}
        side = f.get("index_side") or d["side"]
        what = d.get("underlying") if d.get("instrument") == "options" and d.get("underlying") else d["symbol"]
        events.append({
            "id": f"proposal:{d['id']}", "at": d["created_at"], "kind": "proposal", "actor": "scanner",
            "actor_name": "Scanner", "desk": d["desk_key"], "decision_id": d["id"], "symbol": d["symbol"],
            "outcome": "propose", "title": f"{side} {what} · {(d['setup'] or '').replace('_', ' ')}",
            "text": f"score {d['score']:.1f} on {desk_name.get(d['desk_key'], d['desk_key'])}"
            if d.get("score") is not None else None,
        })
        gate = d.get("gate") or {}
        if gate:
            reasons = gate.get("reasons") or []
            events.append({
                "id": f"gate:{d['id']}", "at": d["created_at"], "kind": "gate", "actor": "risk-gate",
                "actor_name": "Risk gate", "desk": d["desk_key"], "decision_id": d["id"], "symbol": d["symbol"],
                "outcome": "allow" if gate.get("action") == "allow" else "block",
                "title": "Allowed" if gate.get("action") == "allow" else "Blocked",
                "text": reasons[0] if reasons else f"{sum(1 for v in (gate.get('checks') or {}).values() if v)} checks passed",
                "items": reasons,
            })

    for r in _rows(request, """
        select ar.id, ar.created_at, ar.finished_at, ar.agent_key, ar.purpose, ar.status, ar.model, ar.latency_ms,
               ar.cost_usd, ar.verdict, ar.error, ar.decision_id, d.symbol, d.desk_key
        from agent_runs ar left join decisions d on d.id = ar.decision_id
        where ar.created_at >= :since order by ar.created_at desc limit :n""", p):
        v = r.get("verdict") or {}
        head, reasons, risks = _verdict_text(v)
        action = v.get("action") if isinstance(v, dict) else None
        events.append({
            "id": f"run:{r['id']}", "at": r["finished_at"] or r["created_at"], "kind": "agent",
            "actor": r["agent_key"], "actor_name": agent_name.get(r["agent_key"], r["agent_key"]),
            "desk": r.get("desk_key"), "decision_id": r.get("decision_id"), "symbol": r.get("symbol") or v.get("symbol"),
            "purpose": r["purpose"],
            "outcome": "error" if r["status"] != "succeeded" else (action or "note"),
            "title": (r["purpose"] or "").replace("_", " "),
            "text": r.get("error") if r["status"] != "succeeded" else head,
            "items": reasons, "risks": risks,
            "meta": {"model": r["model"], "latency_ms": r["latency_ms"], "cost_usd": r["cost_usd"],
                     "confidence": v.get("confidence") if isinstance(v, dict) else None},
        })

    for pos in _rows(request, """
        select id, decision_id, desk_key, symbol, side, qty, entry_price, opened_at, closed_at, exit_price,
               exit_reason, net_pnl, instrument, opened_at >= :since as opened_in_window
        from positions where mode = 'live' and (opened_at >= :since or closed_at >= :since)
        order by coalesce(closed_at, opened_at) desc limit :n""", p):
        unit = "lot" if pos.get("instrument") in ("futures", "options") else "sh"
        if pos["opened_in_window"]:
            events.append({
                "id": f"fill:{pos['id']}", "at": pos["opened_at"], "kind": "fill", "actor": "paper-broker",
                "actor_name": "Paper fill", "desk": pos["desk_key"], "decision_id": pos["decision_id"],
                "symbol": pos["symbol"], "outcome": "filled",
                "title": f"{pos['side']} {pos['qty']} {unit} {pos['symbol']}", "text": f"@ {pos['entry_price']:,.2f}",
            })
        if pos["closed_at"]:
            pnl = float(pos["net_pnl"] or 0)
            events.append({
                "id": f"exit:{pos['id']}", "at": pos["closed_at"], "kind": "exit", "actor": "paper-broker",
                "actor_name": "Exit", "desk": pos["desk_key"], "decision_id": pos["decision_id"],
                "symbol": pos["symbol"], "outcome": "win" if pnl > 0 else "loss",
                "title": f"Closed {pos['symbol']} · {(pos['exit_reason'] or '').replace('_', ' ')}",
                "text": f"@ {pos['exit_price']:,.2f}" if pos["exit_price"] is not None else None, "value": pnl,
            })

    events.sort(key=lambda e: e["at"] or "", reverse=True)
    return {"now": datetime.now(IST).isoformat(), "events": events[:limit],
            "journeys": [journey(d) for d in decisions[:40]], "stations": STATIONS}


def router() -> APIRouter:
    r = APIRouter()

    @r.get("/live")
    def live(request: Request, hours: int = Query(24, ge=0, le=168), limit: int = Query(150, ge=10, le=500)):
        return build(request, hours, limit)

    return r
