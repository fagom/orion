"""Read endpoints for the trading floor, plus a manual 'scan now' per desk."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import text

from orion.config.snapshot import load_snapshot
from orion.data.candles import IST
from orion.data.openalgo_client import OpenAlgoError, OpenAlgoReadClient
from orion.firm.intraday import IntradayEngine
from orion.firm.ledger import DbLedger
from orion.firm.market import OpenAlgoMarket


def _rows(request: Request, sql: str, params: dict | None = None) -> list[dict[str, Any]]:
    with request.app.state.engine.connect() as c:
        return [_jsonable(dict(r)) for r in c.execute(text(sql), params or {}).mappings().all()]


def _jsonable(d: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in d.items():
        if isinstance(v, datetime | date):
            out[k] = v.isoformat()
        elif v is not None and type(v).__name__ == "Decimal":
            out[k] = float(v)
        elif v is not None and type(v).__name__ == "UUID":
            out[k] = str(v)
        else:
            out[k] = v
    return out


def _today() -> date:
    return datetime.now(IST).date()


def _desks_now(request: Request, snap) -> dict[str, dict]:
    from orion.firm.schedule import desk_schedule

    runner = getattr(request.app.state, "runner", None)
    check = runner.holidays.is_trading_day if runner is not None else None
    now = datetime.now(IST)
    out = {k: desk_schedule(snap, k, now, check) for k in snap.desks}
    crypto = _crypto_desk(request, now)
    if crypto is not None:
        out[crypto["desk_key"]] = crypto
    return out


def _crypto_desk(request: Request, now: datetime) -> dict | None:
    """The crypto desk's schedule row, when it is set up (it runs outside the Indian desk engine)."""
    from orion.config.schema import CryptoConfig
    from orion.crypto.desk import desk_status
    from orion.data.openalgo_client import crypto_configured

    try:
        cfg = CryptoConfig.model_validate(request.app.state.store.get("crypto").data)
    except Exception:  # noqa: BLE001 - no or invalid crypto config: the desk lists only Indian desks
        return None
    configured = crypto_configured()
    if not configured and not cfg.enabled:
        return None
    return desk_status(cfg, now, configured)


def _crypto_today(request: Request, today: date) -> dict[str, float | int]:
    """The crypto book's part of today's firm numbers, in rupees: trades closed today plus open marks (its positions
    run for days, so 'today' is what closed today and what is open now). Kept out of the Indian risk gate."""
    r = _rows(request, """
        select coalesce(sum(net_pnl) filter (where (closed_at at time zone 'Asia/Kolkata')::date = :d), 0) as realized,
               coalesce(sum((case when side = 'BUY' then 1 else -1 end) * (coalesce(last_price, entry_price)
                            - entry_price) * qty * multiplier) filter (where closed_at is null), 0) as unrealized,
               count(*) filter (where closed_at is null) as open,
               count(*) filter (where (opened_at at time zone 'Asia/Kolkata')::date = :d) as opened
        from positions where mode = 'live' and book = 'crypto'
          and (closed_at is null or (closed_at at time zone 'Asia/Kolkata')::date = :d)""", {"d": today})[0]
    realized, unreal = float(r["realized"] or 0), float(r["unrealized"] or 0)
    return {"realized_pnl": round(realized, 2), "unrealized_pnl": round(unreal, 2),
            "day_pnl": round(realized + unreal, 2), "open_positions": int(r["open"] or 0),
            "trades_today": int(r["opened"] or 0)}


def agents_now(request: Request) -> list[dict[str, Any]]:
    """Every agent with its duty status, live activity and runs today (the Agents page and the phone widget)."""
    from orion.firm.schedule import agent_duty

    snap = load_snapshot(request.app.state.store)
    desks = _desks_now(request, snap)
    runner = getattr(request.app.state, "runner", None)
    activity = runner.status.activity if runner is not None else {}
    today = {row["agent_key"]: row for row in _rows(request, """
        select agent_key, count(*) as runs_today, coalesce(sum(cost_usd), 0) as cost_today
        from agent_runs where (created_at at time zone 'Asia/Kolkata')::date = :d group by agent_key
    """, {"d": _today()})}
    last = {row["agent_key"]: row for row in _rows(request, """
        select distinct on (ar.agent_key) ar.agent_key, ar.created_at, ar.purpose, ar.status,
               ar.verdict->>'action' as action, ar.decision_id, d.symbol
        from agent_runs ar left join decisions d on d.id = ar.decision_id
        order by ar.agent_key, ar.created_at desc
    """)}
    out = []
    for key, a in snap.agents.items():
        duty = agent_duty(snap, key, desks, datetime.now(IST))
        doing = activity.get(key)
        out.append({
            "key": key, "name": a.name, "title": a.title, "role": a.role, "model": a.model,
            "status": "working" if doing else duty["duty"], "doing": doing, **duty,
            "runs_today": (today.get(key) or {}).get("runs_today", 0),
            "cost_today": (today.get(key) or {}).get("cost_today", 0.0),
            "last_run": last.get(key),
        })
    order = {"working": 0, "on_duty": 1, "scheduled": 2, "off_duty": 3, "unassigned": 4, "disabled": 5}
    out.sort(key=lambda x: (order.get(x["status"], 9), -(x["runs_today"] or 0), x["name"]))
    return out


def router() -> APIRouter:
    r = APIRouter()

    @r.get("/decisions")
    def decisions(request: Request, day: date | None = None, mode: str = "live",
                  limit: int = Query(100, ge=1, le=1000)):
        return _rows(request, """
            select d.id, d.created_at, d.session_date, d.desk_key, d.symbol, d.exchange, d.side, d.setup, d.score,
                   d.entry, d.stop, d.target, d.proposed_qty, d.final_qty, d.status, d.review->>'mode' as review_mode,
                   d.instrument, d.underlying, d.multiplier,
                   p.net_pnl, p.exit_reason, p.closed_at
            from decisions d left join positions p on p.id = d.position_id
            where d.mode = :mode and (cast(:day as date) is null or d.session_date = :day)
            order by d.created_at desc limit :limit
        """, {"mode": mode, "day": day, "limit": limit})

    @r.get("/decisions/{decision_id}")
    def decision(request: Request, decision_id: str):
        rows = _rows(request, "select * from decisions where id = cast(:id as uuid)", {"id": decision_id})
        if not rows:
            raise HTTPException(404, "Decision not found")
        d = rows[0]
        d["agent_runs"] = _rows(request, """
            select id, created_at, agent_key, agent_version, role, purpose, status, provider, model, latency_ms,
                   input_tokens, output_tokens, cache_read_tokens, cost_usd, verdict, error
            from agent_runs where decision_id = cast(:id as uuid) order by created_at
        """, {"id": decision_id})
        pos = _rows(request, "select * from positions where id = cast(:id as uuid)", {"id": d["position_id"]}) \
            if d.get("position_id") else []
        d["position"] = pos[0] if pos else None
        d["partials"] = _rows(request, "select * from positions where decision_id = cast(:id as uuid) "
                                       "and exit_reason = 'partial' order by closed_at", {"id": decision_id})
        return d

    @r.get("/positions")
    def positions(request: Request, status: str = Query("open", pattern="^(open|closed|all)$"),
                  day: date | None = None, mode: str = "live", limit: int = Query(200, ge=1, le=2000)):
        cond = {"open": "closed_at is null", "closed": "closed_at is not null", "all": "true"}[status]
        return _rows(request, f"""
            select * from positions
            where mode = :mode and {cond}
              and (cast(:day as date) is null or (opened_at at time zone 'Asia/Kolkata')::date = :day)
            order by opened_at desc limit :limit
        """, {"mode": mode, "day": day, "limit": limit})

    @r.get("/agent-runs")
    def agent_runs(request: Request, agent: str | None = None, limit: int = Query(50, ge=1, le=500)):
        return _rows(request, """
            select ar.id, ar.created_at, ar.decision_id, ar.agent_key, ar.agent_version, ar.purpose, ar.status,
                   ar.model, ar.latency_ms, ar.input_tokens, ar.output_tokens, ar.cost_usd, ar.verdict, ar.error,
                   d.symbol, d.side, d.setup
            from agent_runs ar left join decisions d on d.id = ar.decision_id
            where (cast(:agent as text) is null or ar.agent_key = :agent)
            order by ar.created_at desc limit :limit
        """, {"agent": agent, "limit": limit})

    @r.get("/scans")
    def scans(request: Request, limit: int = Query(50, ge=1, le=500), desk: str | None = None,
              day: date | None = None):
        return _rows(request, """
            select id, mode, desk_key, bar_ts, started_at, finished_at, symbols, candidates, error,
                   trace is not null as has_trace
            from scan_runs
            where (cast(:desk as text) is null or desk_key = :desk)
              and (cast(:day as date) is null or (started_at at time zone 'Asia/Kolkata')::date = :day)
            order by started_at desc limit :limit
        """, {"limit": limit, "desk": desk, "day": day})

    @r.get("/scans/{scan_id}")
    def scan(request: Request, scan_id: str):
        """One scan, step by step: its trace, plus every decision it made with the agents' runs and the gate."""
        from orion.firm.trace import summarize

        rows = _rows(request, "select * from scan_runs where id = cast(:id as uuid)", {"id": scan_id})
        if not rows:
            raise HTTPException(404, "Scan not found")
        sc = rows[0]
        decisions = _rows(request, """
            select id, created_at, symbol, underlying, instrument, side, setup, score, status, review, gate,
                   final_qty, entry, stop, target, features->'index_side' as index_side
            from decisions where scan_run_id = cast(:id as uuid) order by created_at
        """, {"id": scan_id})
        runs = _rows(request, """
            select id, created_at, finished_at, decision_id, agent_key, purpose, status, model, latency_ms,
                   input_tokens, output_tokens, cost_usd, verdict, error
            from agent_runs where decision_id = any(cast(:ids as uuid[])) order by created_at
        """, {"ids": [d["id"] for d in decisions]}) if decisions else []
        for d in decisions:
            d["agent_runs"] = [r for r in runs if r["decision_id"] == d["id"]]
        snap = load_snapshot(request.app.state.store)
        desk = snap.desks.get(sc["desk_key"])
        prev_next = _rows(request, """
            select (select id from scan_runs where desk_key = :d and started_at < s.started_at
                    order by started_at desc limit 1) as prev_id,
                   (select id from scan_runs where desk_key = :d and started_at > s.started_at
                    order by started_at limit 1) as next_id
            from scan_runs s where s.id = cast(:id as uuid)
        """, {"d": sc["desk_key"], "id": scan_id})[0]
        return {**sc, "desk_name": desk.name if desk else sc["desk_key"], "trace": sc.get("trace") or [],
                "summary": summarize(sc.get("trace")), "decisions": decisions, **prev_next}

    @r.get("/desks/status")
    def desks_status(request: Request):
        snap = load_snapshot(request.app.state.store)
        desks = _desks_now(request, snap)
        counts = {row["desk_key"]: row for row in _rows(request, """
            select s.desk_key, count(*) as scans, coalesce(sum(s.candidates), 0) as candidates,
                   max(s.started_at) as last_scan_at
            from scan_runs s where s.mode = 'live' and (s.started_at at time zone 'Asia/Kolkata')::date = :d
            group by s.desk_key
        """, {"d": _today()})}
        decided = {row["desk_key"]: row for row in _rows(request, """
            select desk_key, count(*) as decisions, count(*) filter (where status = 'filled') as filled
            from decisions where mode = 'live' and session_date = :d group by desk_key
        """, {"d": _today()})}
        runner = getattr(request.app.state, "runner", None)
        activity = runner.status.activity if runner is not None else {}
        out = []
        for k, d in desks.items():
            c, dd = counts.get(k, {}), decided.get(k, {})
            out.append({**d, "scans_today": c.get("scans", 0), "candidates_today": c.get("candidates", 0),
                        "last_scan_at": c.get("last_scan_at"), "decisions_today": dd.get("decisions", 0),
                        "filled_today": dd.get("filled", 0),
                        "doing": (activity.get(f"desk:{k}") or {}).get("doing")})
        return out

    @r.get("/agents/status")
    def agents_status(request: Request):
        return agents_now(request)

    @r.get("/journal")
    def journal(request: Request, limit: int = Query(100, ge=1, le=1000)):
        return _rows(request, """
            select j.id, j.created_at, j.grade, j.summary, j.entry_timing, j.exit_timing, j.lesson, j.tags,
                   j.decision_id, p.id as position_id, p.desk_key, p.symbol, p.underlying, p.instrument, p.side,
                   p.qty, p.entry_price, p.exit_price, p.exit_reason, p.opened_at, p.closed_at, p.net_pnl,
                   d.setup, d.score
            from journal_entries j
            join positions p on p.id = j.position_id
            left join decisions d on d.id = j.decision_id
            order by p.closed_at desc limit :limit
        """, {"limit": limit})

    @r.get("/journal/stats")
    def journal_stats(request: Request):
        """Expectancy by desk and setup, from closed live paper trades (deterministic, not the agent's view)."""
        rows = _rows(request, """
            select p.desk_key, coalesce(d.setup, '?') as setup, count(*) as trades,
                   count(*) filter (where p.net_pnl > 0) as wins,
                   coalesce(sum(p.net_pnl), 0) as net, coalesce(sum(p.charges), 0) as charges,
                   coalesce(avg(p.net_pnl) filter (where p.net_pnl > 0), 0) as avg_win,
                   coalesce(avg(p.net_pnl) filter (where p.net_pnl <= 0), 0) as avg_loss,
                   coalesce(avg(p.net_pnl), 0) as expectancy,
                   count(j.id) as journaled
            from positions p
            left join decisions d on d.id = p.decision_id
            left join journal_entries j on j.position_id = p.id
            where p.mode = 'live' and p.closed_at is not null
            group by 1, 2 order by 1, 2
        """)
        pending = _rows(request, """
            select count(*) as n from positions p left join journal_entries j on j.position_id = p.id
            where p.mode = 'live' and p.closed_at is not null and j.id is null
        """)[0]["n"]
        return {"by_desk_setup": rows, "pending": pending}

    @r.post("/journal/run")
    def journal_run(request: Request):
        """Write journal entries for closed trades now (the runner also does this after each session)."""
        from orion.firm.journal import write_journal
        from orion.firm.runner import build_reviewer

        runner = getattr(request.app.state, "runner", None)
        reviewer = runner.reviewer if runner is not None else build_reviewer(DbLedger(request.app.state.engine))
        res = write_journal(request.app.state.engine, reviewer, load_snapshot(request.app.state.store),
                            datetime.now(IST))
        return {"written": res.written, "failed": res.failed, "skipped_reason": res.skipped_reason}

    @r.get("/expiries")
    def expiries(frm: date | None = Query(None, alias="from"), to: date | None = None):
        """Every listed futures and options expiry (NFO and MCX) from `from` to `to`; defaults to 60 days."""
        from orion.data.expiry_calendar import calendar

        today = _today()
        start = frm or today
        end = to or today + timedelta(days=60)
        try:
            with OpenAlgoReadClient() as client:
                rows = calendar(today, client)
        except OpenAlgoError as e:
            raise HTTPException(502, str(e)) from None
        out = [{**r, "expiry": r["expiry"].isoformat()} for r in rows if start <= r["expiry"] <= end]
        return {"as_of": today.isoformat(), "rows": out}

    @r.get("/broker/holdings")
    def broker_holdings():
        """The real account's holdings, read-only via OpenAlgo."""
        try:
            with OpenAlgoReadClient() as client:
                data = client.call("holdings") or {}
        except OpenAlgoError as e:
            raise HTTPException(502, str(e)) from None
        return {"holdings": data.get("holdings") or [], "statistics": data.get("statistics") or {}}

    @r.get("/broker/positions")
    def broker_positions():
        """The real account's positions today, read-only via OpenAlgo."""
        try:
            with OpenAlgoReadClient() as client:
                data = client.call("positionbook") or []
        except OpenAlgoError as e:
            raise HTTPException(502, str(e)) from None
        return data if isinstance(data, list) else []

    # -------------------------------------------------------------- long-term book
    @r.get("/longterm/book")
    def lt_book(request: Request):
        from orion.longterm.desk import LongTermDesk

        snap = load_snapshot(request.app.state.store)
        capital = snap.firm.longterm_capital_inr
        desk = LongTermDesk(request.app.state.engine, None, None)
        cash = desk.cash(capital)
        rows = _rows(request, """
            select h.symbol, h.qty, h.avg_cost, coalesce(h.last_price, h.avg_cost) as last_price, h.last_price_at,
                   h.opened_at, t.conviction, t.thesis, t.invalidation
            from lt_holdings h
            left join lateral (select conviction, thesis, invalidation from lt_theses
                               where symbol = h.symbol order by created_at desc limit 1) t on true
            order by h.symbol
        """)
        invested = sum(r["qty"] * r["avg_cost"] for r in rows)
        value = sum(r["qty"] * r["last_price"] for r in rows)
        book = cash + value
        charges = _rows(request, "select coalesce(sum(charges), 0) as c from lt_orders where status = 'filled'")[0]["c"]
        from orion.data.sectors import sector_of
        for r in rows:
            r["value"] = round(r["qty"] * r["last_price"], 2)
            r["weight_pct"] = round(r["value"] / book * 100, 2) if book else 0
            r["pnl"] = round(r["qty"] * (r["last_price"] - r["avg_cost"]), 2)
            r["pnl_pct"] = round((r["last_price"] / r["avg_cost"] - 1) * 100, 2) if r["avg_cost"] else 0
            r["sector"] = sector_of(r["symbol"])
        return {"capital": capital, "cash": cash, "invested": round(invested, 2), "value": round(value, 2),
                "book_value": round(book, 2), "pnl": round(book - capital, 2),
                "pnl_pct": round((book / capital - 1) * 100, 2) if capital else 0, "charges": charges,
                "holdings": rows}

    @r.get("/longterm/runs")
    def lt_runs(request: Request, limit: int = Query(20, ge=1, le=200)):
        return _rows(request, "select * from lt_runs order by started_at desc limit :l", {"l": limit})

    @r.get("/longterm/runs/{run_id}")
    def lt_run(request: Request, run_id: str):
        run = _rows(request, "select * from lt_runs where id = cast(:id as uuid)", {"id": run_id})
        if not run:
            raise HTTPException(404, "Run not found")
        return {
            **run[0],
            "screen": _rows(request, "select symbol, rank, score, eligible, shortlisted, metrics from lt_screens "
                                     "where run_id = cast(:id as uuid) order by rank nulls last, symbol", {"id": run_id}),
            "theses": _rows(request, "select symbol, conviction, thesis, risks, invalidation from lt_theses "
                                     "where run_id = cast(:id as uuid) order by conviction desc, symbol", {"id": run_id}),
            "orders": _rows(request, "select * from lt_orders where run_id = cast(:id as uuid) "
                                     "order by side desc, notional desc", {"id": run_id}),
        }

    @r.get("/longterm/orders")
    def lt_orders(request: Request, status: str | None = None, limit: int = Query(100, ge=1, le=1000)):
        return _rows(request, "select * from lt_orders where (cast(:s as text) is null or status = :s) "
                              "order by created_at desc limit :l", {"s": status, "l": limit})

    def _decide(request: Request, order_id: str, approve: bool):
        with request.app.state.engine.begin() as c:
            row = c.execute(text(
                "update lt_orders set status = :st, decided_at = now(), decided_by = 'board' "
                "where id = cast(:id as uuid) and status = 'pending_approval' returning symbol, side, qty, notional"),
                {"st": "approved" if approve else "rejected", "id": order_id}).mappings().one_or_none()
            if row is None:
                raise HTTPException(409, "This order is no longer waiting for approval")
            c.execute(text("insert into activity_log (actor_type, actor_id, action, entity_kind, entity_key, details) "
                           "values ('user', 'board', :a, 'longterm', :s, cast(:d as jsonb))"),
                      {"a": "longterm.approved" if approve else "longterm.rejected", "s": row["symbol"],
                       "d": json.dumps({"side": row["side"], "qty": row["qty"], "notional": float(row["notional"])})})
        return {"status": "approved" if approve else "rejected"}

    @r.post("/longterm/orders/{order_id}/approve")
    def lt_approve(request: Request, order_id: str):
        return _decide(request, order_id, True)

    @r.post("/longterm/orders/{order_id}/reject")
    def lt_reject(request: Request, order_id: str):
        return _decide(request, order_id, False)

    @r.post("/longterm/run")
    def lt_run_now(request: Request):
        """Rebalance now (in the background). Needs the embedded firm runner."""
        from orion.config.schema import LongTermConfig

        runner = getattr(request.app.state, "runner", None)
        if runner is None:
            raise HTTPException(409, "The firm runner is not running in this process; start Orion with ./orion start")
        cfg = LongTermConfig.model_validate(request.app.state.store.get("longterm").data)
        if not runner.start_longterm_run(load_snapshot(request.app.state.store), cfg, "manual"):
            raise HTTPException(409, "A rebalance is already running")
        return {"started": True}

    # ------------------------------------------------------------ strategy research
    @r.get("/research")
    def rs_overview(request: Request):
        """The researcher's studies (newest first) with their proposals, and when the next one is due."""
        from orion.research.researcher import next_study

        cfg = load_snapshot(request.app.state.store).research
        runs = _rows(request, "select id, started_at, finished_at, trigger, status, summary, evidence from rs_runs "
                              "order by started_at desc limit 26")
        props = _rows(request, "select * from rs_proposals where run_id = any(cast(:ids as uuid[])) "
                               "order by created_at, title", {"ids": [x["id"] for x in runs]})
        for run in runs:
            run["proposals"] = [p for p in props if p["run_id"] == run["id"]]
        return {"runs": runs, "next": next_study(cfg, datetime.now(IST)).isoformat(),
                "running": any(x["status"] == "running" for x in runs)}

    @r.get("/research/pending")
    def rs_pending(request: Request):
        return _rows(request, "select * from rs_proposals where status = 'pending_approval' order by created_at")

    @r.post("/research/proposals/{proposal_id}/{answer}")
    def rs_decide(request: Request, proposal_id: uuid.UUID, answer: Literal["approve", "reject"]):
        from orion.research.researcher import DeskChanged, decide

        try:
            return {"status": decide(request.app.state.engine, request.app.state.store, str(proposal_id),
                                     answer == "approve")}
        except LookupError as e:
            raise HTTPException(404, str(e)) from None
        except DeskChanged as e:
            raise HTTPException(409, str(e)) from None

    @r.post("/research/run")
    def rs_run_now(request: Request):
        """Study the desks now (in the background). Needs the embedded firm runner."""
        runner = getattr(request.app.state, "runner", None)
        if runner is None:
            raise HTTPException(409, "The firm runner is not running in this process; start Orion with ./orion start")
        if not runner.start_research(load_snapshot(request.app.state.store), "manual"):
            raise HTTPException(409, "A study is already running")
        return {"started": True}

    # -------------------------------------------------------------- index trend desk
    @r.get("/trend/book")
    def trd_book(request: Request):
        from orion.config.schema import TrendConfig
        from orion.trend.desk import TrendDesk

        cfg = TrendConfig.model_validate(request.app.state.store.get("trend").data)
        book = TrendDesk(request.app.state.engine).book(cfg)
        book["open"] = [_jsonable(p) for p in book["open"]]
        book["closed"] = [_jsonable(p) for p in book["closed"]]
        return book

    @r.get("/trend/signals")
    def trd_signals(request: Request, limit: int = Query(100, ge=1, le=1000)):
        return _rows(request, "select * from trd_signals order by trade_date desc, created_at desc limit :l",
                     {"l": limit})

    @r.get("/trend/runs")
    def trd_runs(request: Request, limit: int = Query(30, ge=1, le=500)):
        return _rows(request, "select * from trd_runs order by started_at desc limit :l", {"l": limit})

    @r.post("/trend/evaluate")
    def trd_evaluate_now(request: Request, day: date | None = None):
        """Evaluate the trend at a day's close now (default: today), in the background. Needs the firm runner."""
        from orion.config.schema import TrendConfig

        runner = getattr(request.app.state, "runner", None)
        if runner is None:
            raise HTTPException(409, "The firm runner is not running in this process; start Orion with ./orion start")
        cfg = TrendConfig.model_validate(request.app.state.store.get("trend").data)
        d = day or datetime.now(IST).date()
        if not runner.start_trend_eval(cfg, d, "manual"):
            raise HTTPException(409, "An evaluation is already running")
        return {"started": True, "day": d.isoformat()}

    # -------------------------------------------------------------- crypto desk
    @r.get("/crypto/book")
    def cr_book(request: Request):
        from orion.config.schema import CryptoConfig
        from orion.crypto.desk import CryptoDesk
        from orion.data.openalgo_client import crypto_configured

        cfg = CryptoConfig.model_validate(request.app.state.store.get("crypto").data)
        book = CryptoDesk(request.app.state.engine).book(cfg)
        book["open"] = [_jsonable(p) for p in book["open"]]
        book["closed"] = [_jsonable(p) for p in book["closed"]]
        book["configured"] = crypto_configured()
        book["enabled"] = cfg.enabled
        book["timeframe"] = cfg.timeframe
        return book

    @r.get("/crypto/signals")
    def cr_signals(request: Request, limit: int = Query(100, ge=1, le=1000)):
        return _rows(request, "select * from cr_signals order by bar_ts desc, created_at desc limit :l", {"l": limit})

    @r.get("/crypto/runs")
    def cr_runs(request: Request, limit: int = Query(30, ge=1, le=500)):
        return _rows(request, "select * from cr_runs order by started_at desc limit :l", {"l": limit})

    @r.post("/crypto/evaluate")
    def cr_evaluate_now(request: Request):
        """Evaluate the newest closed bar now, in the background (once per bar). Needs the firm runner."""
        from orion.config.schema import CryptoConfig

        runner = getattr(request.app.state, "runner", None)
        if runner is None:
            raise HTTPException(409, "The firm runner is not running in this process; start Orion with ./orion start")
        if runner.crypto.market is None:
            raise HTTPException(409, "No crypto OpenAlgo key is configured (ORION_CRYPTO_OPENALGO_API_KEY)")
        cfg = CryptoConfig.model_validate(request.app.state.store.get("crypto").data)
        if not runner.start_crypto_run(load_snapshot(request.app.state.store), cfg, datetime.now(IST), "manual",
                                       monitor=True):
            raise HTTPException(409, "A crypto run is already in progress")
        return {"started": True}

    # -------------------------------------------------------------- post-results desk
    @r.get("/swing/book")
    def sw_book(request: Request):
        from orion.config.schema import SwingConfig
        from orion.swing.desk import SwingDesk

        cfg = SwingConfig.model_validate(request.app.state.store.get("swing").data)
        book = SwingDesk(request.app.state.engine).book(cfg)
        book["open"] = [_jsonable(p) for p in book["open"]]
        book["closed"] = [_jsonable(p) for p in book["closed"]]
        return book

    @r.get("/swing/signals")
    def sw_signals(request: Request, limit: int = Query(100, ge=1, le=1000)):
        return _rows(request, "select * from sw_signals order by trade_date desc, abs(z) desc limit :l", {"l": limit})

    @r.get("/swing/runs")
    def sw_runs(request: Request, limit: int = Query(30, ge=1, le=500)):
        return _rows(request, "select * from sw_runs order by started_at desc limit :l", {"l": limit})

    @r.post("/swing/scan")
    def sw_scan_now(request: Request, day: date | None = None):
        """Scan a day's bhavcopy now (default: today), in the background. Needs the embedded firm runner."""
        from orion.config.schema import SwingConfig

        runner = getattr(request.app.state, "runner", None)
        if runner is None:
            raise HTTPException(409, "The firm runner is not running in this process; start Orion with ./orion start")
        cfg = SwingConfig.model_validate(request.app.state.store.get("swing").data)
        d = day or datetime.now(IST).date()
        if not runner.start_swing_scan(cfg, d, "manual"):
            raise HTTPException(409, "A scan is already running")
        return {"started": True, "day": d.isoformat()}

    @r.get("/runner")
    def runner_status(request: Request):
        """Live status of the embedded firm runner, or the last signs of life from the database."""
        runner = getattr(request.app.state, "runner", None)
        last = _rows(request, """
            select (select max(started_at) from scan_runs where mode = 'live') as last_scan_at,
                   (select max(taken_at) from account_snapshots) as last_guard_at,
                   (select max(started_at) from recorder_runs where kind = 'eod') as last_record_at
        """)[0]
        return {"embedded": runner is not None, **(runner.status.as_dict() if runner else {"running": None}),
                "db": last}

    @r.get("/account")
    def account(request: Request):
        from orion.config.schema import AccountGuardConfig
        from orion.firm.runner import paper_capital
        from orion.risk.guard import loss_limit, paper_limit

        cfg = AccountGuardConfig.model_validate(request.app.state.store.get("guard").data)
        snap = _rows(request, "select * from account_snapshots order by taken_at desc limit 1")
        halt = _rows(request, "select * from day_halts where session_date = :d", {"d": _today()})
        s = snap[0] if snap else None
        balance = None
        if s and s.get("available_cash") is not None:
            balance = sum(s.get(k) or 0 for k in ("available_cash", "utilised", "collateral"))
        limit = loss_limit(cfg, balance)
        pcap = paper_capital(load_snapshot(request.app.state.store))
        plimit = paper_limit(cfg, pcap)
        fin = lambda x: None if x == float("inf") else round(x, 2)  # noqa: E731
        return {
            "snapshot": s, "balance": balance, "loss_limit_inr": fin(limit),
            "paper_capital_inr": pcap, "paper_loss_limit_inr": fin(plimit),
            "guard": cfg.model_dump(), "halt": halt[0] if halt else None,
            "halted": bool(halt and not halt[0].get("resumed_at")),
        }

    @r.post("/account/resume")
    def resume(request: Request):
        """Board override: resume trading for the rest of today. The guard will not halt again today."""
        ledger = DbLedger(request.app.state.engine, mode="live")
        if not ledger.resume_day(_today(), "board", datetime.now(IST)):
            raise HTTPException(409, "Trading is not halted today")
        return {"resumed": True}

    @r.get("/chains/latest")
    def chains_latest(request: Request):
        """The most recent option-chain snapshot per underlying, summarised (spot, ATM, IV, PCR, OI walls)."""
        rows = _rows(request, """
            select distinct on (underlying) underlying, exchange, expiry, taken_at, underlying_ltp, atm_strike, chain
            from chain_snapshots order by underlying, taken_at desc
        """)
        out = []
        for r in rows:
            chain = r.pop("chain") or []

            def num(side, field, row):
                v = (row.get(side) or {}).get(field)
                try:
                    return float(v)
                except (TypeError, ValueError):
                    return 0.0

            ce_oi = sum(num("ce", "oi", x) for x in chain)
            pe_oi = sum(num("pe", "oi", x) for x in chain)
            atm = next((x for x in chain if float(x.get("strike") or 0) == r["atm_strike"]), None)
            out.append({
                **r, "strikes": len(chain),
                "pcr_oi": round(pe_oi / ce_oi, 2) if ce_oi else None,
                "max_call_oi_strike": max(chain, key=lambda x: num("ce", "oi", x))["strike"] if chain else None,
                "max_put_oi_strike": max(chain, key=lambda x: num("pe", "oi", x))["strike"] if chain else None,
                "atm_ce_iv": num("ce", "implied_volatility", atm) if atm else None,
                "atm_pe_iv": num("pe", "implied_volatility", atm) if atm else None,
                "atm_ce_ltp": num("ce", "ltp", atm) if atm else None,
                "atm_pe_ltp": num("pe", "ltp", atm) if atm else None,
            })
        snaps_today = _rows(request, """
            select count(*) as n from chain_snapshots where (taken_at at time zone 'Asia/Kolkata')::date = :d
        """, {"d": _today()})[0]["n"]
        return {"chains": out, "snapshots_today": snaps_today}

    @r.get("/recorder-runs")
    def recorder_runs(request: Request, limit: int = Query(30, ge=1, le=500)):
        from orion.data.recorder import cause
        rows = _rows(request, """
            select id, kind, started_at, finished_at, contracts, bars, snapshots, errors as error_list
            from recorder_runs order by started_at desc limit :limit
        """, {"limit": limit})
        for r in rows:
            errs = r.pop("error_list") or []
            r["errors"] = len(errs)
            r["first_error"] = errs[0] if errs else None
            r["cause"] = cause(errs)  # grouped: "Broker login invalid ... (20 of 20 calls)"
        return rows

    @r.get("/costs")
    def costs(request: Request):
        start = datetime.now(IST).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        by_agent = _rows(request, """
            select agent_key, model, count(*) as runs, coalesce(sum(cost_usd), 0) as cost_usd,
                   coalesce(sum(input_tokens), 0) as input_tokens, coalesce(sum(output_tokens), 0) as output_tokens,
                   count(*) filter (where status = 'failed') as failed
            from agent_runs where created_at >= :start group by agent_key, model order by cost_usd desc
        """, {"start": start})
        daily = _rows(request, """
            select (created_at at time zone 'Asia/Kolkata')::date as day, coalesce(sum(cost_usd), 0) as cost_usd,
                   count(*) as runs
            from agent_runs where created_at >= now() - interval '14 days' group by 1 order by 1
        """)
        return {"month_start": start.isoformat(), "by_agent": by_agent, "daily": daily,
                "month_total_usd": round(sum(a["cost_usd"] for a in by_agent), 6)}

    @r.get("/firm/status")
    def status(request: Request):
        today = _today()
        snap = load_snapshot(request.app.state.store)
        ledger = DbLedger(request.app.state.engine, mode="live")
        capital = sum(snap.desk_capital(k) for k, d in snap.desks.items() if d.enabled and d.book == 'intraday')
        book = ledger.book_state(today, capital or snap.firm.intraday_capital_inr)
        start = datetime.now(IST).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        last_scan = _rows(request, "select started_at from scan_runs where mode = 'live' "
                                   "order by started_at desc limit 1")
        counts = _rows(request, """
            select count(*) as decisions, count(*) filter (where status = 'filled') as filled,
                   count(*) filter (where status = 'vetoed') as vetoed,
                   count(*) filter (where status = 'blocked') as blocked
            from decisions where mode = 'live' and session_date = :d
        """, {"d": today})[0]
        crypto = _crypto_today(request, today)
        return {
            "session_date": today.isoformat(),
            "trading_enabled": snap.firm.trading_enabled,
            "capital_inr": capital,
            "day_pnl": round(book.day_pnl + crypto["day_pnl"], 2),
            "realized_pnl": round(book.realized_pnl_today + crypto["realized_pnl"], 2),
            "open_positions": len(book.open_positions) + crypto["open_positions"],
            "trades_today": book.trades_today + crypto["trades_today"],
            "crypto": crypto,
            "month_llm_usd": round(ledger.month_spend(start), 4),
            "llm_budget_usd": snap.firm.llm_monthly_budget_usd,
            "last_scan_at": last_scan[0]["started_at"] if last_scan else None,
            **counts,
        }

    @r.get("/charts/daily")
    def daily(request: Request, days: int = Query(14, ge=1, le=90)):
        since = _today() - timedelta(days=days - 1)
        decisions = _rows(request, """
            select session_date as day, status, count(*) as n from decisions
            where mode = 'live' and session_date >= :since group by 1, 2
        """, {"since": since})
        pnl = _rows(request, """
            select (opened_at at time zone 'Asia/Kolkata')::date as day, coalesce(sum(net_pnl), 0) as net_pnl,
                   count(*) filter (where net_pnl > 0) as wins, count(*) filter (where net_pnl is not null) as closed
            from positions where mode = 'live' and opened_at >= :since group by 1
        """, {"since": since})
        return {"since": since.isoformat(), "days": days, "decisions": decisions, "pnl": pnl}

    @r.post("/desks/{desk_key}/scan")
    def scan_now(request: Request, desk_key: str):
        """Run one live scan of a desk now (Paperclip's 'Invoke'). Same pipeline as the runner."""
        snap = load_snapshot(request.app.state.store)
        if desk_key not in snap.desks:
            raise HTTPException(404, f"No desk '{desk_key}'")
        from orion.firm.runner import build_reviewer

        ledger = DbLedger(request.app.state.engine, mode="live")
        try:
            with OpenAlgoReadClient() as client:
                from orion.firm.instruments import LiveExpiries, LiveOptionPicker
                from orion.firm.option_chain import LiveChainSource
                from orion.firm.stock_checks import NseBanList

                engine = IntradayEngine(ledger, OpenAlgoMarket(client), build_reviewer(ledger),
                                        LiveExpiries(client), LiveOptionPicker(client),
                                        chains=LiveChainSource(client, request.app.state.engine),
                                        bans=NseBanList())
                res = engine.scan(snap, desk_key, datetime.now(IST))
        except OpenAlgoError as e:
            raise HTTPException(502, str(e)) from None
        return {"scan_id": res.scan_id, "symbols": res.symbols, "candidates": res.candidates,
                "decisions": res.decisions, "errors": res.errors}

    return r
