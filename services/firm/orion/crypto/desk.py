"""The crypto trend desk: paper positions in BTC / ETH / SOL perpetual futures, two 4-hour rules side by side.

    each bar close (+ settle)   read the closed bars -> per rule: exit an open position on its exit signal, or
                                enter on an entry signal (Crypto Analyst review, risk sizing, paper fill)
    every minute                mark open positions; close one whose initial stop is hit

Prices, fees and P&L are in USDT. One position per contract per rule. The desk never places a real order: the
crypto OpenAlgo client is read-only like the main one.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import Engine, text

from orion.config.schema import CryptoConfig
from orion.crypto.signals import RuleState, reason, state, warmup

log = logging.getLogger("orion.crypto")

TF = {"1h": timedelta(hours=1), "4h": timedelta(hours=4), "15m": timedelta(minutes=15)}
RULE_TEXT = {
    "donchian55": "Donchian breakout: enter when a 4h bar closes beyond the highest high / lowest low of the previous "
                  "{n} bars; exit when a bar closes back through the {m}-bar channel; initial stop {k} ATR.",
    "ema20_50": "EMA cross: enter when EMA {f} crosses EMA {s} at a 4h close; exit on the opposite cross; initial "
                "stop {k} ATR.",
}

Bars = Callable[[str, str, datetime, datetime], pd.DataFrame]   # symbol, interval, start, end -> UTC-indexed OHLCV
Quote = Callable[[str], "dict[str, Any] | None"]                # symbol -> {ltp, bid, ask, ...}
LotSize = Callable[[str], float]                                 # symbol -> minimum quantity step


@dataclass
class Market:
    bars: Bars
    quote: Quote
    lot: LotSize


@dataclass
class EvalResult:
    run_id: str | None
    status: str
    signals: int = 0
    note: str | None = None


def last_closed_bar(cfg: CryptoConfig, now: datetime) -> datetime:
    """Start time of the newest bar that has closed at least `settle_seconds` ago (bars are aligned to UTC)."""
    step = TF[cfg.timeframe]
    t = now.astimezone(UTC) - timedelta(seconds=cfg.settle_seconds)
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    current_start = epoch + ((t - epoch) // step) * step
    return current_start - step


class CryptoDesk:
    def __init__(self, engine: Engine, market: Market | None = None, reviewer=None,
                 on_event: Callable[[dict], None] | None = None):
        self.engine = engine
        self.market = market        # None: reporting only
        self.reviewer = reviewer
        self.on_event = on_event

    # ------------------------------------------------------------------ bar close
    def evaluated(self, bar_ts: datetime) -> bool:
        with self.engine.connect() as c:
            return bool(c.execute(text("select 1 from cr_runs where bar_ts = :b and status = 'succeeded' limit 1"),
                                  {"b": bar_ts}).first())

    def evaluate(self, cfg: CryptoConfig, snap, now: datetime, trigger: str = "schedule",
                 config_version: int | None = None) -> EvalResult:
        """Read the newest closed bar and act on it. Idempotent per bar; 'no_data' until every contract has it."""
        bar_ts = last_closed_bar(cfg, now)
        if self.evaluated(bar_ts):
            return EvalResult(None, "succeeded", note="already evaluated")
        with self.engine.begin() as c:
            run_id = str(c.execute(text("insert into cr_runs (bar_ts, trigger, config_version) values (:b, :t, :v) "
                                        "returning id"), {"b": bar_ts, "t": trigger, "v": config_version}).scalar_one())
        try:
            step = TF[cfg.timeframe]
            start = bar_ts - step * int(warmup(cfg) * 2 + 50)
            states: dict[str, Any] = {}
            readings: dict[str, dict[str, RuleState]] = {}
            frames: dict[str, pd.DataFrame] = {}
            for sym in cfg.symbols:
                bars = self.market.bars(sym, cfg.timeframe, start, now)
                bars = bars[bars.index <= bar_ts]
                if bars.empty or bars.index[-1] != bar_ts:
                    last = bars.index[-1].isoformat() if len(bars) else "nothing"
                    self._finish(run_id, "no_data", note=f"{sym}: no {cfg.timeframe} bar for {bar_ts:%Y-%m-%d %H:%M} "
                                 f"UTC yet (latest {last})")
                    return EvalResult(run_id, "no_data")
                frames[sym] = bars
                readings[sym] = {}
                for strat in cfg.strategies:
                    st = state(strat, bars, cfg)
                    if st is not None:
                        readings[sym][strat] = st
                        states[f"{sym}/{strat}"] = st.as_dict()
            made = 0
            for sym, by_rule in readings.items():
                for strat, st in by_rule.items():
                    made += self._act(cfg, snap, run_id, bar_ts, sym, strat, st, frames, now)
            self._finish(run_id, "succeeded", states=states, signals=made)
            return EvalResult(run_id, "succeeded", made)
        except Exception as e:  # keep the runner alive; the run row says what broke
            log.exception("Crypto evaluation failed for %s", bar_ts)
            self._finish(run_id, "failed", error=f"{type(e).__name__}: {e}"[:500])
            return EvalResult(run_id, "failed", note=str(e))

    def _act(self, cfg, snap, run_id, bar_ts, sym, strat, st: RuleState, frames, now) -> int:
        pos = self._open(sym, strat)
        made = 0
        if pos is not None and st.exits(pos["side"]):
            sid = self._signal(run_id, bar_ts, sym, strat, "exit", pos["side"], reason(strat, "exit", cfg), st.close,
                               None) or self._signal_id(bar_ts, sym, strat, "exit")
            if not self._close(cfg, pos, "signal", now):
                # fail the run: the runner retries the bar a minute later, and the exit is not lost
                raise RuntimeError(f"{sym}: no quote to close the {strat} position")
            self._decide(sid, "done", "closed")
            return 1   # no flip on the bar that closed the trade (as tested)
        if pos is None and st.entry:
            sid = self._signal(run_id, bar_ts, sym, strat, "enter", st.entry, reason(strat, "enter", cfg), st.close,
                               st.stop)
            if sid:
                made += 1
                self._enter(cfg, snap, sid, sym, strat, st, frames, now)
        return made

    # ------------------------------------------------------------------ entries
    def _enter(self, cfg: CryptoConfig, snap, sid: str, sym: str, strat: str, st: RuleState,
               frames: dict[str, pd.DataFrame], now: datetime) -> None:
        equity = cfg.capital_usdt + self._realized(strat)
        lost_today = -min(0.0, self._realized(strat, since=now.astimezone(UTC).replace(hour=0, minute=0, second=0,
                                                                                         microsecond=0)))
        if lost_today >= cfg.capital_usdt * cfg.daily_loss_pct / 100:
            self._decide(sid, "skipped", f"daily loss stop: {lost_today:,.2f} USDT lost today")
            return
        q = self.market.quote(sym)
        long = st.entry == "BUY"
        fill = _fill_price(q, long, cfg.half_spread_pct) if q else None
        if fill is None:
            self._decide(sid, "failed", "no quote to fill at")
            return
        risk_unit = (fill - st.stop) if long else (st.stop - fill)
        if not risk_unit > 0:
            self._decide(sid, "skipped", f"price already through the stop ({fill:g} vs {st.stop:g})")
            return
        lot = self.market.lot(sym) or 0.001
        qty = min(equity * cfg.risk_per_trade_pct / 100 / risk_unit, equity * cfg.max_leverage / fill)
        review, mult = self._review(cfg, snap, sym, strat, st, fill, qty, equity, frames, now)
        if mult <= 0:
            self._decide(sid, "vetoed", review.get("note") or "rejected", review)
            return
        qty = math.floor(qty * mult / lot + 1e-9) * lot
        if qty < lot:
            self._decide(sid, "skipped", f"size rounds to zero (one step of {lot:g} risks "
                                         f"{lot * risk_unit:,.2f} USDT)", review)
            return
        with self.engine.begin() as c:
            pid = str(c.execute(text("""
                insert into cr_positions (signal_id, strategy, symbol, side, qty, entry_price, entry_at, initial_stop,
                                          stop, last_price, last_at)
                values (cast(:sid as uuid), :st, :sym, :side, :q, :px, :at, :stop, :stop, :px, :at) returning id"""),
                {"sid": sid, "st": strat, "sym": sym, "side": st.entry, "q": qty, "px": fill, "at": now,
                 "stop": st.stop}).scalar_one())
        self._decide(sid, "filled", f"{st.entry} {qty:g} @ {fill:g}", review)
        self._emit({"event": "entry", "position_id": pid, "strategy": strat, "symbol": sym, "side": st.entry,
                    "qty": qty, "price": fill, "stop": st.stop})

    def _review(self, cfg, snap, sym, strat, st: RuleState, fill, qty, equity, frames, now) -> tuple[dict, float]:
        """The Crypto Analyst's verdict as (review record, size multiplier); 1.0 when review is off or unavailable."""
        if not cfg.use_agents or self.reviewer is None or snap is None:
            return {"mode": "rules", "note": "agent review is off"}, 1.0
        facts = self._facts(cfg, sym, strat, st, fill, qty, equity, frames, now)
        step = self.reviewer.review_signal(snap, "crypto-analyst", facts, label=f"reviewing {st.entry} {sym}")
        if step is None:
            return {"mode": "rules", "note": "Crypto Analyst unavailable (off, missing or out of budget)"}, 1.0
        rec = {"mode": "agent", **step.__dict__}
        if step.outcome == "error":
            if snap.scoring.on_agent_error == "reject":
                return {**rec, "note": f"Agent failed; policy is to skip the trade ({step.note})"}, 0.0
            return {**rec, "note": f"Agent failed; the rule's signal stands ({step.note})"}, 1.0
        if step.outcome == "reject":
            return rec, 0.0
        return rec, step.multiplier if step.outcome == "reduce" else 1.0

    def _facts(self, cfg, sym, strat, st: RuleState, fill, qty, equity, frames, now) -> dict[str, Any]:
        bars = frames[sym]
        recent = [{"t": ts.strftime("%m-%d %H:%M"), "o": round(r.open, 6), "h": round(r.high, 6), "l": round(r.low, 6),
                   "c": round(r.close, 6)} for ts, r in bars.tail(12).iterrows()]
        day_ago = bars["close"].iloc[-7] if len(bars) > 7 else bars["close"].iloc[0]
        facts: dict[str, Any] = {
            "contract": f"CRYPTO:{sym} (USDT-margined perpetual)",
            "time_utc": now.astimezone(UTC).strftime("%Y-%m-%d %H:%M %a"),
            "rule": strat, "rule_definition": RULE_TEXT[strat].format(n=cfg.donchian_bars, m=max(2, cfg.donchian_bars // 2),
                                                                       f=cfg.ema_fast, s=cfg.ema_slow, k=cfg.stop_atr),
            "side": st.entry, "signal_close": st.close, "fill": fill, "initial_stop": st.stop, "atr_14": st.atr,
            "rule_levels": st.detail, "change_24h_pct": round((st.close / day_ago - 1) * 100, 2),
            "proposed_qty": qty, "risk_usdt": round(qty * abs(fill - st.stop), 2),
            "notional_usdt": round(qty * fill, 2), "book_equity_usdt": round(equity, 2),
            "recent_4h_bars_oldest_first": recent,
        }
        btc = next((k for k in frames if k.startswith("BTC")), None)
        if btc and btc != sym:
            b = frames[btc]["close"]
            facts["btc_context"] = {"close": float(b.iloc[-1]), "change_24h_pct": round((b.iloc[-1] / b.iloc[-7] - 1) * 100, 2),
                                    "above_ema50": bool(b.iloc[-1] > b.ewm(span=50, adjust=True).mean().iloc[-1])}
        return facts

    # ------------------------------------------------------------------ every minute
    def monitor(self, cfg: CryptoConfig, now: datetime) -> int:
        """Mark open positions and close those whose stop is hit. Returns how many closed."""
        closed = 0
        for p in self._open_all():
            q = self.market.quote(p["symbol"])
            ltp = _num(q.get("ltp")) if q else None
            if not ltp:
                continue
            with self.engine.begin() as c:
                c.execute(text("update cr_positions set last_price = :p, last_at = :t where id = :id"),
                          {"p": ltp, "t": now, "id": p["id"]})
            stop = float(p["stop"])
            if (ltp <= stop) if p["side"] == "BUY" else (ltp >= stop):
                closed += bool(self._close(cfg, p, "stop", now, quote=q))
        return closed

    # ------------------------------------------------------------------ closing
    def _close(self, cfg: CryptoConfig, p, why: str, now: datetime, quote: dict | None = None) -> bool:
        q = quote or self.market.quote(p["symbol"])
        long = p["side"] == "BUY"
        px = _fill_price(q, not long, cfg.half_spread_pct) if q else None
        if px is None:
            return False
        qty, entry = float(p["qty"]), float(p["entry_price"])
        gross = (px - entry) * qty if long else (entry - px) * qty
        fees = (entry + px) * qty * cfg.taker_fee_pct / 100
        net = gross - fees
        with self.engine.begin() as c:
            c.execute(text("""update cr_positions set status = 'closed', exit_price = :px, exit_at = :t, exit_reason = :r,
                              gross_pnl = :g, fees = :f, net_pnl = :n, last_price = :px, last_at = :t
                              where id = :id and status = 'open'"""),
                      {"px": px, "t": now, "r": why, "g": round(gross, 4), "f": round(fees, 4), "n": round(net, 4),
                       "id": p["id"]})
        risk = abs(entry - float(p["initial_stop"])) * qty
        self._emit({"event": "exit", "position_id": str(p["id"]), "strategy": p["strategy"], "symbol": p["symbol"],
                    "side": p["side"], "qty": qty, "entry": entry, "price": px, "net_pnl": round(net, 2),
                    "r": round(net / risk, 2) if risk else None, "reason": why})
        return True

    # ------------------------------------------------------------------ book
    def book(self, cfg: CryptoConfig) -> dict[str, Any]:
        with self.engine.connect() as c:
            open_ = [dict(r) for r in c.execute(text(
                "select * from cr_positions where status = 'open' order by entry_at desc")).mappings()]
            closed = [dict(r) for r in c.execute(text(
                "select * from cr_positions where status = 'closed' order by exit_at desc limit 200")).mappings()]
            stats = {r["strategy"]: dict(r) for r in c.execute(text("""
                select strategy, count(*) trades, count(*) filter (where net_pnl > 0) wins,
                       coalesce(sum(net_pnl), 0) realized, coalesce(sum(fees), 0) fees
                from cr_positions where status = 'closed' group by strategy""")).mappings()}
        rules = []
        for strat in cfg.strategies:
            s = stats.get(strat, {"trades": 0, "wins": 0, "realized": 0, "fees": 0})
            unreal = sum(_unrealized(p) for p in open_ if p["strategy"] == strat)
            realized = float(s["realized"])
            rules.append({"strategy": strat, "capital": cfg.capital_usdt, "realized": round(realized, 2),
                          "unrealized": round(unreal, 2), "equity": round(cfg.capital_usdt + realized + unreal, 2),
                          "trades": int(s["trades"]), "wins": int(s["wins"]), "fees": round(float(s["fees"]), 2),
                          "open": sum(1 for p in open_ if p["strategy"] == strat)})
        for p in open_:
            p["unrealized"] = round(_unrealized(p), 2)
        return {"rules": rules, "open": open_, "closed": closed}

    # ------------------------------------------------------------------ rows
    def _open(self, sym: str, strat: str):
        with self.engine.connect() as c:
            return c.execute(text("select * from cr_positions where symbol = :s and strategy = :st and status = 'open'"),
                             {"s": sym, "st": strat}).mappings().first()

    def _open_all(self) -> list:
        with self.engine.connect() as c:
            return list(c.execute(text("select * from cr_positions where status = 'open'")).mappings())

    def _realized(self, strat: str, since: datetime | None = None) -> float:
        with self.engine.connect() as c:
            return float(c.execute(text("select coalesce(sum(net_pnl), 0) from cr_positions where strategy = :s and "
                                        "status = 'closed' and (cast(:t as timestamptz) is null or exit_at >= :t)"),
                                   {"s": strat, "t": since}).scalar_one())

    def _signal(self, run_id, bar_ts, sym, strat, action, side, why, close, stop) -> str | None:
        with self.engine.begin() as c:
            r = c.execute(text("""
                insert into cr_signals (run_id, bar_ts, symbol, strategy, action, side, reason, close, stop)
                values (cast(:run as uuid), :b, :sym, :st, :a, :side, :r, :c, :stop)
                on conflict (bar_ts, symbol, strategy, action) do nothing returning id"""),
                {"run": run_id, "b": bar_ts, "sym": sym, "st": strat, "a": action, "side": side, "r": why, "c": close,
                 "stop": stop}).first()
        return str(r[0]) if r else None

    def _signal_id(self, bar_ts, sym, strat, action) -> str:
        with self.engine.connect() as c:
            return str(c.execute(text("select id from cr_signals where bar_ts = :b and symbol = :s and strategy = :st "
                                      "and action = :a"), {"b": bar_ts, "s": sym, "st": strat, "a": action}).scalar_one())

    def _decide(self, sid: str, status: str, why: str, review: dict | None = None) -> None:
        with self.engine.begin() as c:
            c.execute(text("""update cr_signals set status = :s, status_reason = :r, decided_at = now(),
                              review = coalesce(cast(:rv as jsonb), review) where id = cast(:id as uuid)"""),
                      {"s": status, "r": why[:500], "rv": json.dumps(review, default=str) if review else None, "id": sid})

    def _finish(self, run_id: str, status: str, *, states: dict | None = None, signals: int = 0,
                note: str | None = None, error: str | None = None) -> None:
        with self.engine.begin() as c:
            c.execute(text("""update cr_runs set finished_at = now(), status = :s, signals = :n,
                              states = coalesce(cast(:st as jsonb), states),
                              notes = case when cast(:note as text) is null then notes
                                           else notes || jsonb_build_array(cast(:note as text)) end,
                              error = :e where id = cast(:id as uuid)"""),
                      {"s": status, "n": signals, "st": json.dumps(states) if states is not None else None,
                       "note": note, "e": error, "id": run_id})

    def _emit(self, event: dict) -> None:
        if self.on_event is not None:
            try:
                self.on_event(event)
            except Exception:  # an alert must never stop the desk
                log.exception("crypto alert failed")


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def _fill_price(q: dict | None, buying: bool, half_spread_pct: float) -> float | None:
    """Paper fill: the ask to buy, the bid to sell; LTP plus/minus the half-spread when the book side is missing."""
    if not q:
        return None
    side = _num(q.get("ask" if buying else "bid"))
    if side:
        return side
    ltp = _num(q.get("ltp"))
    if not ltp:
        return None
    return ltp * (1 + half_spread_pct / 100) if buying else ltp * (1 - half_spread_pct / 100)


def _unrealized(p) -> float:
    last = float(p["last_price"] or p["entry_price"])
    entry, qty = float(p["entry_price"]), float(p["qty"])
    return (last - entry) * qty if p["side"] == "BUY" else (entry - last) * qty
