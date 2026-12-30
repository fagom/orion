"""Phone widget: a read-only summary of the firm, fetched with a revocable widget key.

The key is separate from sign-in: it can read this one summary and nothing else. Keys are shown once
and stored only as SHA-256 hashes. Managing keys needs a signed-in session like any other API route.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from orion.api.firm_routes import _desks_now, agents_now
from orion.config.snapshot import load_snapshot
from orion.data.candles import IST
from orion.firm.ledger import DbLedger

WIDGET_PATH = "/api/widget"


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _rows(request: Request, sql: str, params: dict | None = None) -> list[dict]:
    with request.app.state.engine.connect() as c:
        return [dict(r) for r in c.execute(text(sql), params or {}).mappings()]


class KeyBody(BaseModel):
    name: str = Field("iPhone widget", min_length=1, max_length=60)


def summary(request: Request) -> dict:
    today = datetime.now(IST).date()
    snap = load_snapshot(request.app.state.store)
    ledger = DbLedger(request.app.state.engine, mode="live")
    capital = sum(snap.desk_capital(k) for k, d in snap.desks.items() if d.enabled and d.book == "intraday")
    book = ledger.book_state(today, capital or snap.firm.intraday_capital_inr)
    acct = _rows(request, "select available_cash, utilised, collateral, broker_day_pnl, taken_at "
                          "from account_snapshots order by taken_at desc limit 1")
    halt = _rows(request, "select reason, resumed_at from day_halts where session_date = :d", {"d": today})
    counts = _rows(request, "select count(*) as decisions, count(*) filter (where status = 'filled') as filled "
                            "from decisions where mode = 'live' and session_date = :d", {"d": today})[0]
    last_scan = _rows(request, "select started_at from scan_runs where mode = 'live' order by started_at desc limit 1")
    pending = _rows(request, "select (select count(*) from lt_orders where status = 'pending_approval') + "
                             "(select count(*) from rs_proposals where status = 'pending_approval') as n")[0]["n"]
    opened = _rows(request, """
        select symbol, side, qty, entry_price, coalesce(last_price, entry_price) as last, coalesce(multiplier, 1) as m
        from positions where mode = 'live' and closed_at is null order by opened_at desc limit 4
    """)
    today_pos = _rows(request, """
        select desk_key, symbol, side, opened_at, closed_at, exit_reason, closed_at is null as open,
               coalesce(net_pnl, (case when side = 'BUY' then 1 else -1 end)
                        * (coalesce(exit_price, last_price, entry_price) - entry_price) * qty * coalesce(multiplier, 1))
                 as pnl
        from positions
        where mode = 'live' and ((opened_at at time zone 'Asia/Kolkata')::date = :d or closed_at is null)
    """, {"d": today})
    for p in today_pos:
        p["pnl"] = round(float(p["pnl"] or 0), 2)

    desk_state = _desks_now(request, snap)
    desks = []
    for k, d in snap.desks.items():
        if not d.enabled or d.book != "intraday":
            continue
        mine = [p for p in today_pos if p["desk_key"] == k]
        st = desk_state.get(k) or {}
        if st.get("in_session"):
            state = "live" if st.get("entries_open") else "managing"
        elif st.get("trading_day") and st.get("next_scan_at") and st["next_scan_at"][:10] == today.isoformat():
            state = "opens " + st["session_open"]
        else:
            state = "closed"
        desks.append({"key": k, "name": d.name, "state": state, "trades": len(mine),
                      "open": sum(1 for p in mine if p["open"]), "pnl": round(sum(p["pnl"] for p in mine), 2)})
    cr = desk_state.get("crypto")
    if cr and cr.get("enabled"):
        mine = [p for p in today_pos if p["desk_key"] == "crypto"]
        desks.append({"key": "crypto", "name": cr["name"], "state": "live", "trades": len(mine),
                      "open": sum(1 for p in mine if p["open"]), "pnl": round(sum(p["pnl"] for p in mine), 2)})

    closed = sorted((p for p in today_pos if not p["open"]), key=lambda p: p["closed_at"])
    curve, run = [], 0.0
    for p in closed:
        run += p["pnl"]
        curve.append([p["closed_at"].astimezone(IST).strftime("%H:%M"), round(run, 2)])
    open_mtm = sum(p["pnl"] for p in today_pos if p["open"])
    if open_mtm:
        curve.append([datetime.now(IST).strftime("%H:%M"), round(run + open_mtm, 2)])
    wins = sum(1 for p in closed if p["pnl"] > 0)

    recent = sorted(today_pos, key=lambda p: (not p["open"], -(p["closed_at"] or p["opened_at"]).timestamp()))[:6]
    trades = [{"symbol": p["symbol"], "side": p["side"], "open": p["open"], "exit_reason": p["exit_reason"],
               "time": (p["closed_at"] or p["opened_at"]).astimezone(IST).strftime("%H:%M"), "pnl": p["pnl"]}
              for p in recent]

    agents = [{"key": x["key"], "name": x["name"], "status": x["status"], "doing": (x.get("doing") or {}).get("doing"),
               "runs_today": x["runs_today"]} for x in agents_now(request)]
    llm_today = _rows(request, "select coalesce(sum(cost_usd), 0) as c from agent_runs "
                               "where (created_at at time zone 'Asia/Kolkata')::date = :d", {"d": today})[0]["c"]

    a = acct[0] if acct else None
    balance = sum(float(a.get(k) or 0) for k in ("available_cash", "utilised", "collateral")) if a else None
    return {
        "firm": snap.firm.name,
        "as_of": datetime.now(IST).isoformat(timespec="seconds"),
        "paper": {"day_pnl": round(book.day_pnl, 2), "realized_pnl": round(book.realized_pnl_today, 2),
                  "open_positions": len(book.open_positions), "trades_today": book.trades_today, **counts},
        "account": {"balance": round(balance, 2) if balance is not None else None,
                    "day_pnl": float(a["broker_day_pnl"]) if a and a.get("broker_day_pnl") is not None else None,
                    "as_of": a["taken_at"].isoformat() if a else None},
        "halted": bool(halt and not halt[0]["resumed_at"]),
        "halt_reason": halt[0]["reason"] if halt else None,
        "trading_enabled": snap.firm.trading_enabled,
        "pending_approvals": pending,
        "last_scan_at": last_scan[0]["started_at"].isoformat() if last_scan else None,
        "positions": [{"symbol": p["symbol"], "side": p["side"],
                       "pnl": round((1 if p["side"] == "BUY" else -1) * (float(p["last"]) - float(p["entry_price"]))
                                    * p["qty"] * float(p["m"]), 2)} for p in opened],
        "desks": desks,
        "trades": trades,
        "curve": curve,
        "win_rate": round(wins / len(closed), 3) if closed else None,
        "agents": agents,
        "llm_usd_today": round(float(llm_today), 4),
    }


def widget_router() -> APIRouter:
    r = APIRouter()

    @r.get("/widget")
    def widget(request: Request):
        auth = request.headers.get("authorization", "")
        key = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not key:
            raise HTTPException(401, "Widget key required")
        with request.app.state.engine.begin() as c:
            row = c.execute(text("update widget_keys set last_used_at = now() where key_hash = :h "
                                 "and revoked_at is null returning id"), {"h": _hash(key)}).first()
        if row is None:
            raise HTTPException(401, "Invalid or revoked widget key")
        return summary(request)

    @r.get("/widget-keys")
    def list_keys(request: Request):
        return _rows(request, "select id, name, prefix, created_at, last_used_at from widget_keys "
                              "where revoked_at is null order by created_at desc")

    @r.post("/widget-keys")
    def create_key(body: KeyBody, request: Request):
        key = "orw_" + secrets.token_urlsafe(24)
        with request.app.state.engine.begin() as c:
            row = c.execute(text("insert into widget_keys (name, prefix, key_hash) values (:n, :p, :h) "
                                 "returning id, name, prefix, created_at"),
                            {"n": body.name, "p": key[:8], "h": _hash(key)}).mappings().one()
        return {**dict(row), "key": key}  # the only time the key is returned

    @r.delete("/widget-keys/{key_id}")
    def revoke_key(key_id: str, request: Request):
        with request.app.state.engine.begin() as c:
            n = c.execute(text("update widget_keys set revoked_at = now() where id = cast(:i as uuid) "
                               "and revoked_at is null"), {"i": key_id}).rowcount
        if not n:
            raise HTTPException(404, "No such key")
        return {"ok": True}

    return r
