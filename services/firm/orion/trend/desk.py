"""The index trend desk: a paper book of NIFTY / BANKNIFTY calls, 30-75 days out, held for weeks.

    after the close   read each index's daily closes -> trend state -> pending entry or exit signals
    entry time        (next session, near its close) exits first, then rolls (< roll_dte days left), then entries
    every 15 minutes  mark open legs

A trade is one or more legs: a roll closes a leg and opens the next one under the same trade id. The desk
never places a real order.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Engine, text

from orion.config.schema import PaperBrokerConfig, TrendConfig
from orion.paper.charges import round_trip
from orion.trend.signals import evaluate

log = logging.getLogger("orion.trend")

HISTORY_DAYS = 600        # calendar days of closes: ~400 sessions, plenty for the 50-day EMA
ENTRY_WINDOW_MIN = 12     # quote failures are retried this long after the entry time, then the action gives up

Closes = Callable[[str, date, date], "list[tuple[date, float]]"]   # symbol, from, to -> [(day, close)]
Expiries = Callable[[str, date], "list[date]"]                       # root, today -> option expiries
Chain = Callable[[str, date, int], dict]                             # root, expiry, strikes each side -> chain
Quote = Callable[[str], "dict[str, Any] | None"]                     # option symbol -> quote


@dataclass
class Market:
    closes: Closes
    expiries: Expiries
    chain: Chain
    quote: Quote


@dataclass
class Pick:
    option_symbol: str
    expiry: date
    strike: float
    lot: int
    lots: int
    price: float
    spot: float
    note: str


@dataclass
class EvalResult:
    run_id: str | None
    status: str
    signals: int = 0
    note: str | None = None


class TrendDesk:
    def __init__(self, engine: Engine, market: Market | None = None, is_trading_day: Callable[[date], bool] | None = None):
        self.engine = engine
        self.market = market  # None: reporting only
        self.is_trading_day = is_trading_day or (lambda d: d.weekday() < 5)

    # ------------------------------------------------------------ after the close
    def evaluated(self, d: date) -> bool:
        with self.engine.connect() as c:
            return bool(c.execute(text("select 1 from trd_runs where trade_date = :d and status = 'succeeded' "
                                       "limit 1"), {"d": d}).first())

    def evaluate(self, cfg: TrendConfig, d: date, trigger: str = "schedule", config_version: int | None = None
                 ) -> EvalResult:
        """Trend states and signals at day d's close. Idempotent per day; 'no_data' until d's bar is out."""
        if self.evaluated(d):
            return EvalResult(None, "succeeded", note="already evaluated")
        with self.engine.begin() as c:
            run_id = str(c.execute(text("insert into trd_runs (trade_date, trigger, config_version) "
                                        "values (:d, :t, :v) returning id"),
                                   {"d": d, "t": trigger, "v": config_version}).scalar_one())
        try:
            states, made = {}, 0
            for sym in cfg.symbols:
                bars = [(day, px) for day, px in self.market.closes(sym, d - timedelta(days=HISTORY_DAYS), d)
                        if day <= d and px > 0]
                if not bars or bars[-1][0] != d:
                    last = bars[-1][0].isoformat() if bars else "nothing"
                    self._finish(run_id, "no_data", note=f"{sym}: no daily close for {d} yet (latest {last})")
                    return EvalResult(run_id, "no_data")
                since = self._open_trade_since(sym)
                st = evaluate(sym, [b[0] for b in bars], [b[1] for b in bars], fast=cfg.ema_fast,
                              slow=cfg.ema_slow, atr_sessions=cfg.atr_sessions, trail_atr=cfg.trail_atr,
                              in_trade_since=since)
                states[sym] = st.as_dict()
                if since is None and st.crossed_up:
                    made += self._signal(run_id, d, sym, "enter", "10-day average crossed above the 50-day"
                                         if (cfg.ema_fast, cfg.ema_slow) == (10, 50) else "fast average crossed up",
                                         st.close)
                elif since is not None and st.exit:
                    made += self._signal(run_id, d, sym, "exit", st.exit_reason or "trend over", st.close)
            self._finish(run_id, "succeeded", states=states, signals=made)
            return EvalResult(run_id, "succeeded", made)
        except Exception as e:  # keep the runner alive; the run row says what broke
            log.exception("Index trend evaluation failed for %s", d)
            self._finish(run_id, "failed", error=f"{type(e).__name__}: {e}"[:500])
            return EvalResult(run_id, "failed", note=str(e))

    def _open_trade_since(self, sym: str) -> date | None:
        """The signal day of the symbol's live trade: an open leg, or an entry still waiting to fill."""
        with self.engine.connect() as c:
            r = c.execute(text("select signal_date from trd_positions where symbol = :s and status = 'open' "
                               "order by entry_at desc limit 1"), {"s": sym}).first()
            if r:
                return r[0]
            r = c.execute(text("select trade_date from trd_signals where symbol = :s and action = 'enter' "
                               "and status = 'pending' order by trade_date desc limit 1"), {"s": sym}).first()
        return r[0] if r else None

    def _signal(self, run_id: str, d: date, sym: str, action: str, reason: str, close: float) -> int:
        with self.engine.begin() as c:
            n = c.execute(text("""
                insert into trd_signals (run_id, trade_date, symbol, action, reason, close)
                values (cast(:run as uuid), :d, :s, :a, :r, :c)
                on conflict (trade_date, symbol, action) do nothing"""),
                {"run": run_id, "d": d, "s": sym, "a": action, "r": reason, "c": round(close, 2)}).rowcount
        return n

    def _finish(self, run_id: str, status: str, *, states: dict | None = None, signals: int = 0,
                note: str | None = None, error: str | None = None) -> None:
        import json

        with self.engine.begin() as c:
            c.execute(text("""update trd_runs set finished_at = now(), status = :s, signals = :n,
                              states = coalesce(cast(:st as jsonb), states),
                              notes = case when cast(:note as text) is null then notes
                                           else notes || jsonb_build_array(cast(:note as text)) end,
                              error = :e where id = cast(:id as uuid)"""),
                      {"s": status, "n": signals, "st": json.dumps(states) if states is not None else None,
                       "note": note, "e": error, "id": run_id})

    # ------------------------------------------------------------ next session, near the close
    def act(self, cfg: TrendConfig, paper: PaperBrokerConfig, now: datetime) -> dict[str, int]:
        """Exits, rolls and entries due today. Safe to call repeatedly: each does its work once."""
        today = now.date()
        prev = self._prev_session(today)
        late = now >= datetime.combine(today, _hhmm(cfg.entry_time), now.tzinfo) + timedelta(minutes=ENTRY_WINDOW_MIN)
        with self.engine.begin() as c:   # a signal older than the previous session missed its session
            c.execute(text("update trd_signals set status = 'expired', status_reason = 'missed its session', "
                           "decided_at = now() where status = 'pending' and trade_date < :p"), {"p": prev})
        done = {"exits": 0, "rolls": 0, "entries": 0}

        # 1. exits
        with self.engine.connect() as c:
            exits = c.execute(text("select * from trd_signals where status = 'pending' and action = 'exit' "
                                   "and trade_date = :p"), {"p": prev}).mappings().all()
        for s in exits:
            legs = self._open_legs(s["symbol"])
            ok = True
            for p in legs:
                px = self._exit_price(cfg, p, late)
                if px is None:
                    ok = False
                    continue
                self._close(p, px, "trend", now, paper)
                done["exits"] += 1
            if ok:
                self._decide(s["id"], "done", f"sold {len(legs)} leg(s)" if legs else "nothing open")

        # 2. rolls: legs with too few days left move to a later expiry under the same trade
        for p in self._open_legs(None):
            if (p["expiry"] - today).days >= cfg.roll_dte:
                continue
            px = self._exit_price(cfg, p, late)
            if px is None:
                continue
            self._close(p, px, "roll", now, paper)
            done["rolls"] += 1
            pick, why = self.pick(cfg, p["symbol"], today, self._stake(cfg))
            if pick is None:
                log.info("Index trend: %s trade ends at the roll (%s)", p["symbol"], why)
                with self.engine.begin() as c:
                    c.execute(text("update trd_positions set exit_reason = :r where id = :id"),
                              {"r": f"roll: no new leg ({why})", "id": p["id"]})
                continue
            self._open(pick, p["trade_id"], p["signal_id"], p["signal_date"], now)

        # 3. entries
        with self.engine.connect() as c:
            entries = c.execute(text("select * from trd_signals where status = 'pending' and action = 'enter' "
                                     "and trade_date = :p"), {"p": prev}).mappings().all()
        for s in entries:
            if self._open_legs(s["symbol"]):
                self._decide(s["id"], "skipped", "a trade is already open")
                continue
            pick, why = self.pick(cfg, s["symbol"], today, self._stake(cfg))
            if pick is None:
                if late or not why.startswith("no quote"):
                    self._decide(s["id"], "skipped", why)
                continue
            self._open(pick, s["id"], s["id"], s["trade_date"], now)
            self._decide(s["id"], "filled", f"{pick.lots} lot(s) of {pick.option_symbol} at ₹{pick.price:,.2f}"
                                            f" ({pick.note})")
            done["entries"] += 1
        return done

    def pick(self, cfg: TrendConfig, root: str, today: date, stake: float) -> tuple[Pick | None, str]:
        """The deepest in-the-money call (up to max_itm_pct below spot) whose whole lot fits the stake, in the
        expiry nearest target_dte within [min_dte, max_dte]. Needs a two-sided quote within max_spread_pct."""
        try:
            exps = [e for e in self.market.expiries(root, today) if cfg.min_dte <= (e - today).days <= cfg.max_dte]
        except Exception as e:  # noqa: BLE001 - any data failure means: try again in a minute
            return None, f"no quote: expiries failed ({e})"
        if not exps:
            return None, f"no {root} expiry {cfg.min_dte}-{cfg.max_dte} days out"
        cheapest = None
        for exp in sorted(exps, key=lambda e: abs((e - today).days - cfg.target_dte)):
            try:
                ch = self.market.chain(root, exp, 40)
            except Exception as e:  # noqa: BLE001 - any data failure means: try again in a minute
                return None, f"no quote: option chain failed ({e})"
            spot = _num(ch.get("underlying_ltp"))
            rows = ch.get("chain") or []
            if spot <= 0 or not rows:
                continue
            atm = min((_num(r.get("strike")) for r in rows), key=lambda k: abs(k - spot))
            floor_k = spot * (1 - cfg.max_itm_pct / 100)
            for r in sorted(rows, key=lambda r: _num(r.get("strike"))):   # deepest first
                k, ce = _num(r.get("strike")), r.get("ce") or {}
                if not floor_k <= k <= atm:
                    continue
                bid, ask, lot = _num(ce.get("bid")), _num(ce.get("ask")), int(_num(ce.get("lotsize")))
                if bid <= 0 or ask <= 0 or lot <= 0 or not ce.get("symbol"):
                    continue
                if (ask - bid) / ((ask + bid) / 2) * 100 > cfg.max_spread_pct:
                    continue
                cost = ask * lot
                cheapest = cost if cheapest is None else min(cheapest, cost)
                lots = math.floor(stake / cost)
                if lots >= 1:
                    itm = (spot - k) / spot * 100
                    return Pick(ce["symbol"], exp, k, lot, lots, round(ask, 2), spot,
                                f"{itm:.1f}% in the money, {(exp - today).days} days"), ""
        if cheapest is None:
            return None, (f"no {root} call between ATM and {cfg.max_itm_pct:g}% ITM with a quote inside "
                          f"{cfg.max_spread_pct:g}% spread")
        return None, f"one lot costs at least ₹{cheapest:,.0f}, above the ₹{stake:,.0f} stake"

    def _open(self, pick: Pick, trade_id, signal_id, signal_date: date, now: datetime) -> None:
        with self.engine.begin() as c:
            c.execute(text("""
                insert into trd_positions (trade_id, signal_id, signal_date, symbol, option_symbol, expiry, strike,
                                           lot, lots, qty, entry_price, entry_at, entry_spot, last_price, last_at)
                values (:tid, :sid, :sd, :sym, :osym, :exp, :k, :lot, :lots, :qty, :px, :at, :spot, :px, :at)"""),
                {"tid": trade_id, "sid": signal_id, "sd": signal_date, "sym": _root(pick.option_symbol),
                 "osym": pick.option_symbol, "exp": pick.expiry, "k": pick.strike, "lot": pick.lot,
                 "lots": pick.lots, "qty": pick.lots * pick.lot, "px": pick.price, "at": now, "spot": pick.spot})

    def _exit_price(self, cfg: TrendConfig, p, late: bool) -> float | None:
        q = self.market.quote(p["option_symbol"]) or {}
        bid, ltp = _num(q.get("bid")), _num(q.get("ltp"))
        if bid > 0:
            return round(bid, 2)
        if ltp > 0:
            return round(ltp * (1 - cfg.half_spread_pct / 100), 2)
        if late:   # no quote all window: book at the last mark rather than hold on
            return round(float(p["last_price"] or p["entry_price"]), 2)
        return None

    def _close(self, p, px: float, reason: str, now: datetime, paper: PaperBrokerConfig) -> None:
        entry, qty = float(p["entry_price"]), int(p["qty"])
        gross = round((px - entry) * qty, 2)
        charges = round_trip(paper, side="BUY", qty=qty, entry=entry, exit=px, instrument="options",
                             exchange="NFO").total
        with self.engine.begin() as c:
            c.execute(text("""update trd_positions set status = 'closed', exit_price = :px, exit_at = :at,
                              exit_reason = :r, gross_pnl = :g, charges = :ch, net_pnl = :n, last_price = :px,
                              last_at = :at where id = :id and status = 'open'"""),
                      {"px": px, "at": now, "r": reason, "g": gross, "ch": charges, "n": round(gross - charges, 2),
                       "id": p["id"]})

    def _decide(self, signal_id, status: str, reason: str) -> None:
        with self.engine.begin() as c:
            c.execute(text("update trd_signals set status = :s, status_reason = :r, decided_at = now() "
                           "where id = :id"), {"s": status, "r": reason, "id": signal_id})

    def _open_legs(self, sym: str | None) -> list:
        q = "select * from trd_positions where status = 'open'" + (" and symbol = :s" if sym else "")
        with self.engine.connect() as c:
            return list(c.execute(text(q + " order by entry_at"), {"s": sym}).mappings().all())

    def _stake(self, cfg: TrendConfig) -> float:
        """stake_pct of capital plus realised P&L, but never more than the cash left."""
        b = self._money(cfg)
        return max(0.0, min((cfg.capital_inr + b["realised"]) * cfg.stake_pct / 100, b["cash"]))

    def _money(self, cfg: TrendConfig) -> dict[str, float]:
        with self.engine.connect() as c:
            r = c.execute(text("""
                select coalesce(sum(entry_price * qty) filter (where status = 'open'), 0) as at_cost,
                       coalesce(sum((coalesce(last_price, entry_price) - entry_price) * qty)
                                filter (where status = 'open'), 0) as unreal,
                       coalesce(sum(net_pnl) filter (where status = 'closed'), 0) as realised,
                       coalesce(sum(charges) filter (where status = 'closed'), 0) as charges
                from trd_positions""")).mappings().one()
        realised, at_cost = float(r["realised"]), float(r["at_cost"])
        return {"realised": realised, "at_cost": at_cost, "unrealised": float(r["unreal"]),
                "charges": float(r["charges"]), "cash": cfg.capital_inr + realised - at_cost}

    def _prev_session(self, d: date) -> date:
        p = d - timedelta(days=1)
        while not self.is_trading_day(p):
            p -= timedelta(days=1)
        return p

    # ------------------------------------------------------------ marks and reporting
    def mark(self, now: datetime) -> int:
        n = 0
        for p in self._open_legs(None):
            ltp = _num((self.market.quote(p["option_symbol"]) or {}).get("ltp"))
            if ltp > 0:
                with self.engine.begin() as c:
                    c.execute(text("update trd_positions set last_price = :p, last_at = :at where id = :id"),
                              {"p": ltp, "at": now, "id": p["id"]})
                n += 1
        return n

    def book(self, cfg: TrendConfig) -> dict[str, Any]:
        m = self._money(cfg)
        with self.engine.connect() as c:
            open_ = [dict(r) for r in c.execute(text(
                "select * from trd_positions where status = 'open' order by entry_at")).mappings()]
            legs = [dict(r) for r in c.execute(text(
                "select * from trd_positions where status = 'closed' order by exit_at desc limit 500")).mappings()]
            trades = c.execute(text("""
                select count(*) as n, count(*) filter (where net > 0) as wins from (
                    select trade_id, sum(net_pnl) as net from trd_positions group by trade_id
                    having bool_and(status = 'closed')) t""")).mappings().one()
        return {
            "capital": cfg.capital_inr, "stake": round(self._stake(cfg), 2), "cash": round(m["cash"], 2),
            "equity": round(cfg.capital_inr + m["realised"] + m["unrealised"], 2),
            "realised": round(m["realised"], 2), "unrealised": round(m["unrealised"], 2), "charges": m["charges"],
            "trades": int(trades["n"]), "wins": int(trades["wins"]), "open": open_, "closed": legs,
        }


def _root(option_symbol: str) -> str:
    for r in ("BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTY"):
        if option_symbol.startswith(r):
            return r
    i = 0
    while i < len(option_symbol) and option_symbol[i].isalpha():
        i += 1
    return option_symbol[:i]


def _num(v) -> float:
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))
