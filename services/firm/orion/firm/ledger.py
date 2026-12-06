"""Where the firm records what it does: scan runs, decisions, agent runs, paper positions.

`DbLedger` writes to Postgres (live trading and persisted replays).
`MemoryLedger` keeps everything in memory (fast replays, tests, self-tuning
validation in Phase 4). Both implement the same methods.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine, text

from orion.data.candles import IST
from orion.firm.trace import summarize
from orion.risk.gate import BookState, OpenPosition


@dataclass
class PositionRow:
    id: str
    desk_key: str
    decision_id: str | None
    symbol: str
    exchange: str
    side: str
    qty: int
    entry_price: float
    stop: float
    target: float
    opened_at: datetime
    closed_at: datetime | None = None
    exit_price: float | None = None
    exit_reason: str | None = None
    gross_pnl: float | None = None
    charges: float | None = None
    net_pnl: float | None = None
    last_price: float | None = None
    instrument: str = "equity"
    underlying: str | None = None
    multiplier: float = 1.0
    initial_stop: float | None = None   # the stop at entry: 1R = |entry - initial_stop|
    best_price: float | None = None     # most favourable price since entry
    partial_done: bool = False

    def as_open(self, group_of: Callable[["PositionRow"], str] | None = None) -> OpenPosition:
        return OpenPosition(self.symbol, self.side, self.qty, self.entry_price, self.last_price or self.entry_price,
                            self.multiplier, group_of(self) if group_of else "")


@dataclass
class AgentRunRow:
    id: str
    decision_id: str | None
    agent_key: str
    agent_version: int
    role: str
    purpose: str
    status: str = "running"
    provider: str | None = None
    model: str | None = None
    latency_ms: int | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    verdict: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime | None = None


@dataclass
class MemoryLedger:
    mode: str = "replay"
    scan_runs: dict[str, dict] = field(default_factory=dict)
    decisions: dict[str, dict] = field(default_factory=dict)
    agent_runs: dict[str, AgentRunRow] = field(default_factory=dict)
    positions: dict[str, PositionRow] = field(default_factory=dict)
    halts: dict[date, dict] = field(default_factory=dict)

    # day halts -------------------------------------------------------
    def day_halt(self, day: date) -> str | None:
        h = self.halts.get(day)
        return h["reason"] if h and not h.get("resumed_at") else None

    def halt_day(self, day: date, *, source: str, reason: str, flattened: int = 0) -> bool:
        if day in self.halts:
            return False
        self.halts[day] = {"source": source, "reason": reason, "flattened": flattened}
        return True

    def set_flattened(self, day: date, n: int) -> None:
        if day in self.halts:
            self.halts[day]["flattened"] = n

    def resume_day(self, day: date, by: str, at: datetime) -> bool:
        h = self.halts.get(day)
        if not h or h.get("resumed_at"):
            return False
        h.update(resumed_at=at, resumed_by=by)
        return True

    # scans ------------------------------------------------------------
    def start_scan(self, desk_key: str, bar_ts: datetime | None) -> str:
        sid = str(uuid.uuid4())
        self.scan_runs[sid] = {"desk_key": desk_key, "bar_ts": bar_ts}
        return sid

    def finish_scan(self, scan_id: str, *, symbols: int, candidates: int, error: str | None = None,
                    trace: list | None = None) -> None:
        self.scan_runs[scan_id].update(symbols=symbols, candidates=candidates, error=error, trace=trace)

    # decisions --------------------------------------------------------
    def insert_decision(self, rec: dict[str, Any]) -> str | None:
        key = (rec["desk_key"], rec["symbol"], rec["setup"], rec["side"], rec["session_date"])
        if any((d["desk_key"], d["symbol"], d["setup"], d["side"], d["session_date"]) == key
               for d in self.decisions.values()):
            return None
        did = str(uuid.uuid4())
        self.decisions[did] = {**rec, "id": did}
        return did

    def option_signal_seen(self, desk_key: str, underlying: str, setup: str, side: str, day) -> bool:
        """An options desk already acted (bought or skipped) on this setup and direction today."""
        return any(d["desk_key"] == desk_key and d.get("underlying") == underlying and d["setup"] == setup
                   and (d.get("features") or {}).get("index_side") == side and d["session_date"] == day
                   for d in self.decisions.values())

    def update_decision(self, decision_id: str, **fields: Any) -> None:
        self.decisions[decision_id].update(fields)

    # agent runs ------------------------------------------------------
    def save_agent_run(self, run: AgentRunRow) -> None:
        self.agent_runs[run.id] = run

    def link_agent_run(self, run_id: str, decision_id: str) -> None:
        if run_id in self.agent_runs:
            self.agent_runs[run_id].decision_id = decision_id

    def month_spend(self, month_start: datetime, agent_key: str | None = None) -> float:
        return sum(r.cost_usd for r in self.agent_runs.values() if agent_key is None or r.agent_key == agent_key)

    # positions -------------------------------------------------------
    def open_positions(self, desk_key: str | None = None) -> list[PositionRow]:
        return [p for p in self.positions.values()
                if p.closed_at is None and (desk_key is None or p.desk_key == desk_key)]

    def open_position(self, row: PositionRow) -> str:
        self.positions[row.id] = replace(row, initial_stop=row.initial_stop or row.stop,
                                         best_price=row.best_price or row.entry_price)
        return row.id

    def update_exit_state(self, position_id: str, *, stop: float, best_price: float, partial_done: bool) -> None:
        p = self.positions[position_id]
        self.positions[position_id] = replace(p, stop=stop, best_price=best_price, partial_done=partial_done)

    def book_partial(self, position_id: str, qty: int, **closed: Any) -> str:
        """Close `qty` of an open position as its own closed row (same decision); the rest stays open."""
        p = self.positions[position_id]
        part_id = str(uuid.uuid4())
        self.positions[part_id] = replace(p, id=part_id, qty=qty, **closed)
        self.positions[position_id] = replace(p, qty=p.qty - qty, partial_done=True)
        return part_id

    def close_position(self, position_id: str, **fields: Any) -> None:
        self.positions[position_id] = replace(self.positions[position_id], **fields)

    def mark(self, position_id: str, price: float, at: datetime) -> None:
        self.positions[position_id].last_price = price

    def book_state(self, day: date, capital: float, desk_key: str | None = None,
                   group_of: Callable[[PositionRow], str] | None = None) -> BookState:
        today = [p for p in self.positions.values()
                 if p.opened_at.date() == day and (desk_key is None or p.desk_key == desk_key)]
        realized = sum(p.net_pnl or 0 for p in today if p.closed_at is not None)
        last_entry = max((p.opened_at for p in today), default=None)
        trades = len({p.decision_id or p.id for p in today})  # a partial exit is not a new trade
        by_trade: dict[str, list[PositionRow]] = {}
        for p in today:
            by_trade.setdefault(p.decision_id or p.id, []).append(p)
        losses = sum(1 for rows in by_trade.values()
                     if all(r.closed_at is not None for r in rows) and sum(r.net_pnl or 0 for r in rows) < 0)
        return BookState(capital, [p.as_open(group_of) for p in self.open_positions(desk_key)], realized,
                         trades, last_entry, losses)


class DbLedger:
    def __init__(self, engine: Engine, mode: str = "live"):
        self.engine = engine
        self.mode = mode

    # scans ------------------------------------------------------------
    def start_scan(self, desk_key: str, bar_ts: datetime | None) -> str:
        with self.engine.begin() as c:
            return str(c.execute(
                text("insert into scan_runs (mode, desk_key, bar_ts) values (:m, :d, :b) returning id"),
                {"m": self.mode, "d": desk_key, "b": bar_ts},
            ).scalar_one())

    def finish_scan(self, scan_id: str, *, symbols: int, candidates: int, error: str | None = None,
                    trace: list | None = None) -> None:
        with self.engine.begin() as c:
            c.execute(
                text("update scan_runs set finished_at = now(), symbols = :s, candidates = :c, error = :e, "
                     "trace = cast(:t as jsonb), trace_summary = cast(:ts as jsonb) where id = :id"),
                {"s": symbols, "c": candidates, "e": error, "id": scan_id,
                 "t": json.dumps(trace, default=str) if trace is not None else None,
                 "ts": json.dumps(summarize(trace)) if trace is not None else None},
            )

    # decisions --------------------------------------------------------
    _JSON = ("score_parts", "features", "review", "gate", "config_versions")

    def insert_decision(self, rec: dict[str, Any]) -> str | None:
        params = {k: (json.dumps(v) if k in self._JSON else v) for k, v in rec.items()}
        cols = ", ".join(params)
        vals = ", ".join(f"cast(:{k} as jsonb)" if k in self._JSON else f":{k}" for k in params)
        with self.engine.begin() as c:
            rid = c.execute(
                text(f"insert into decisions (mode, {cols}) values (:mode, {vals}) "
                     "on conflict do nothing returning id"),
                {"mode": self.mode, **params},
            ).scalar_one_or_none()
        return str(rid) if rid else None

    def option_signal_seen(self, desk_key: str, underlying: str, setup: str, side: str, day) -> bool:
        with self.engine.connect() as c:
            return c.execute(text(
                "select exists (select 1 from decisions where mode = :m and desk_key = :k and underlying = :u "
                "and setup = :s and features->>'index_side' = :side and session_date = :d)"),
                {"m": self.mode, "k": desk_key, "u": underlying, "s": setup, "side": side, "d": day}).scalar_one()

    def update_decision(self, decision_id: str, **fields: Any) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k} = cast(:{k} as jsonb)" if k in self._JSON else f"{k} = :{k}" for k in fields)
        params = {k: (json.dumps(v) if k in self._JSON else v) for k, v in fields.items()}
        with self.engine.begin() as c:
            c.execute(text(f"update decisions set {sets} where id = :id"), {**params, "id": decision_id})

    # agent runs ------------------------------------------------------
    def link_agent_run(self, run_id: str, decision_id: str) -> None:
        with self.engine.begin() as c:
            c.execute(text("update agent_runs set decision_id = :d where id = :i"), {"d": decision_id, "i": run_id})

    def save_agent_run(self, r: AgentRunRow) -> None:
        with self.engine.begin() as c:
            c.execute(
                text(
                    """
                    insert into agent_runs (id, decision_id, agent_key, agent_version, role, purpose, status,
                      provider, model, finished_at, latency_ms, input_tokens, output_tokens, cache_read_tokens,
                      cache_write_tokens, cost_usd, verdict, error)
                    values (:id, :decision_id, :agent_key, :agent_version, :role, :purpose, :status, :provider,
                      :model, now(), :latency_ms, :input_tokens, :output_tokens, :cache_read_tokens,
                      :cache_write_tokens, :cost_usd, cast(:verdict as jsonb), :error)
                    """
                ),
                {**{k: v for k, v in r.__dict__.items() if k != "created_at"},
                 "verdict": json.dumps(r.verdict) if r.verdict is not None else None},
            )

    def month_spend(self, month_start: datetime, agent_key: str | None = None) -> float:
        with self.engine.connect() as c:
            return float(c.execute(
                text("select coalesce(sum(cost_usd), 0) from agent_runs where created_at >= :start "
                     "and (cast(:a as text) is null or agent_key = :a)"),
                {"start": month_start, "a": agent_key},
            ).scalar_one())

    # day halts -------------------------------------------------------
    def day_halt(self, day: date) -> str | None:
        with self.engine.connect() as c:
            return c.execute(
                text("select reason from day_halts where session_date = :d and resumed_at is null"), {"d": day}
            ).scalar_one_or_none()

    def halt_day(self, day: date, *, source: str, reason: str, flattened: int = 0) -> bool:
        """Halt `day` once. Returns False if the day was already halted (or halted then resumed)."""
        with self.engine.begin() as c:
            inserted = c.execute(
                text("insert into day_halts (session_date, source, reason, flattened) values (:d, :s, :r, :f) "
                     "on conflict (session_date) do nothing returning session_date"),
                {"d": day, "s": source, "r": reason, "f": flattened},
            ).scalar_one_or_none()
            if inserted:
                c.execute(
                    text("insert into activity_log (actor_type, actor_id, action, entity_kind, entity_key, details) "
                         "values ('system', 'account-guard', 'firm.halted', 'firm', 'default', cast(:d as jsonb))"),
                    {"d": json.dumps({"session_date": day.isoformat(), "source": source, "reason": reason})},
                )
        return inserted is not None

    def set_flattened(self, day: date, n: int) -> None:
        with self.engine.begin() as c:
            c.execute(text("update day_halts set flattened = :n where session_date = :d"), {"n": n, "d": day})

    def resume_day(self, day: date, by: str, at: datetime) -> bool:
        with self.engine.begin() as c:
            done = c.execute(
                text("update day_halts set resumed_at = :at, resumed_by = :by "
                     "where session_date = :d and resumed_at is null returning session_date"),
                {"at": at, "by": by, "d": day},
            ).scalar_one_or_none()
            if done:
                c.execute(
                    text("insert into activity_log (actor_type, actor_id, action, entity_kind, entity_key, details) "
                         "values ('user', :by, 'firm.resumed', 'firm', 'default', cast(:d as jsonb))"),
                    {"by": by, "d": json.dumps({"session_date": day.isoformat()})},
                )
        return done is not None

    # positions -------------------------------------------------------
    _POS_COLS = ("id, desk_key, decision_id, symbol, exchange, side, qty, entry_price, stop, target, opened_at, "
                 "closed_at, exit_price, exit_reason, gross_pnl, charges, net_pnl, last_price, instrument, "
                 "underlying, multiplier, initial_stop, best_price, partial_done")

    def _rows(self, sql: str, params: dict) -> list[PositionRow]:
        with self.engine.connect() as c:
            rows = c.execute(text(sql), params).mappings().all()
        out = []
        for r in rows:
            d = dict(r)
            d["id"] = str(d["id"])
            d["decision_id"] = str(d["decision_id"]) if d["decision_id"] else None
            for k in ("entry_price", "stop", "target", "exit_price", "gross_pnl", "charges", "net_pnl", "last_price",
                      "multiplier", "initial_stop", "best_price"):
                d[k] = float(d[k]) if d[k] is not None else None
            out.append(PositionRow(**d))
        return out

    def open_positions(self, desk_key: str | None = None) -> list[PositionRow]:
        return self._rows(
            f"select {self._POS_COLS} from positions where mode = :m and book = 'intraday' and closed_at is null "
            "and (cast(:d as text) is null or desk_key = :d) order by opened_at", {"m": self.mode, "d": desk_key},
        )

    def open_position(self, row: PositionRow) -> str:
        with self.engine.begin() as c:
            c.execute(
                text(
                    """
                    insert into positions (id, mode, book, desk_key, decision_id, symbol, exchange, side, qty,
                      entry_price, stop, target, opened_at, last_price, last_price_at, instrument, underlying,
                      multiplier, initial_stop, best_price)
                    values (:id, :mode, 'intraday', :desk_key, :decision_id, :symbol, :exchange, :side, :qty,
                      :entry_price, :stop, :target, :opened_at, :entry_price, :opened_at, :instrument, :underlying,
                      :multiplier, :stop, :entry_price)
                    """
                ),
                {"mode": self.mode, **{k: getattr(row, k) for k in (
                    "id", "desk_key", "decision_id", "symbol", "exchange", "side", "qty", "entry_price", "stop",
                    "target", "opened_at", "instrument", "underlying", "multiplier")}},
            )
        return row.id

    def close_position(self, position_id: str, **fields: Any) -> None:
        sets = ", ".join(f"{k} = :{k}" for k in fields)
        with self.engine.begin() as c:
            c.execute(text(f"update positions set {sets} where id = :id and closed_at is null"),
                      {**fields, "id": position_id})

    def update_exit_state(self, position_id: str, *, stop: float, best_price: float, partial_done: bool) -> None:
        with self.engine.begin() as c:
            c.execute(text("update positions set stop = :s, best_price = :b, partial_done = :p "
                           "where id = :id and closed_at is null"),
                      {"s": stop, "b": best_price, "p": partial_done, "id": position_id})

    def book_partial(self, position_id: str, qty: int, **closed: Any) -> str:
        part_id = str(uuid.uuid4())
        with self.engine.begin() as c:
            c.execute(text(
                """
                insert into positions (id, mode, book, desk_key, decision_id, symbol, exchange, side, qty, entry_price,
                  stop, target, opened_at, closed_at, exit_price, exit_reason, gross_pnl, charges, net_pnl, last_price,
                  last_price_at, instrument, underlying, multiplier, initial_stop, best_price, partial_done)
                select :pid, mode, book, desk_key, decision_id, symbol, exchange, side, :q, entry_price, stop, target,
                  opened_at, :closed_at, :exit_price, :exit_reason, :gross_pnl, :charges, :net_pnl, :exit_price,
                  :closed_at, instrument, underlying, multiplier, initial_stop, best_price, true
                from positions where id = :id and closed_at is null and qty > :q
                """), {"pid": part_id, "q": qty, "id": position_id, **closed})
            c.execute(text("update positions set qty = qty - :q, partial_done = true where id = :id "
                           "and closed_at is null and qty > :q"), {"q": qty, "id": position_id})
        return part_id

    def mark(self, position_id: str, price: float, at: datetime) -> None:
        with self.engine.begin() as c:
            c.execute(text("update positions set last_price = :p, last_price_at = :at where id = :id"),
                      {"p": price, "at": at, "id": position_id})

    def book_state(self, day: date, capital: float, desk_key: str | None = None,
                   group_of: Callable[[PositionRow], str] | None = None) -> BookState:
        with self.engine.connect() as c:
            row = c.execute(
                text(
                    """
                    with today as (
                        select * from positions
                        where mode = :m and book = 'intraday'
                          and (opened_at at time zone 'Asia/Kolkata')::date = :d
                          and (cast(:desk as text) is null or desk_key = :desk)
                    ), trades as (  -- a partial exit is part of its trade, not a trade of its own
                        select bool_and(closed_at is not null) as closed, coalesce(sum(net_pnl), 0) as net
                        from today group by coalesce(decision_id, id)
                    )
                    select (select coalesce(sum(net_pnl) filter (where closed_at is not null), 0) from today)
                               as realized,
                           (select count(*) from trades) as trades,
                           (select max(opened_at) from today) as last_entry,
                           (select count(*) from trades where closed and net < 0) as losses
                    """
                ),
                {"m": self.mode, "d": day, "desk": desk_key},
            ).one()
        last_entry = row.last_entry.astimezone(IST) if row.last_entry else None
        return BookState(capital, [p.as_open(group_of) for p in self.open_positions(desk_key)], float(row.realized),
                         int(row.trades), last_entry, int(row.losses))
