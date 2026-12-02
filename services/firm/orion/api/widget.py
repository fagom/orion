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
    pending = _rows(request, "select count(*) as n from lt_orders where status = 'pending_approval'")[0]["n"]
    opened = _rows(request, """
        select symbol, side, qty, entry_price, coalesce(last_price, entry_price) as last, coalesce(multiplier, 1) as m
        from positions where mode = 'live' and closed_at is null order by opened_at desc limit 4
    """)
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
