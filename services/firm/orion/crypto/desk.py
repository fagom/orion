"""The crypto trend desk: paper positions in BTC / ETH / SOL perpetual futures, two 4-hour rules side by side.

    each bar close (+ settle)   read the closed bars -> per rule: exit an open position on its exit signal, or
                                enter on an entry signal (Crypto Analyst review, risk sizing, paper fill)
    every minute                mark open positions; close one whose initial stop is hit

Prices, fees and P&L are in USDT on the desk's own tables (cr_*). Every reading, entry signal, agent review and
trade is also written to the shared ledger (scan_runs, decisions, agent_runs, positions) under desk "crypto" and
book "crypto", with P&L converted to rupees at the configured rate, so it shows on Live, Floor, Decisions and
Positions like the Indian desks. The intraday engine reads only book "intraday", so it never manages these.
One position per contract per rule. The desk never places a real order: the crypto OpenAlgo client is read-only.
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
from orion.data.candles import IST
from orion.firm.trace import ScanTrace, summarize

log = logging.getLogger("orion.crypto")

DESK_KEY = "crypto"
DESK_NAME = "Crypto desk"
EXCHANGE = "CRYPTO"
RULE_NAME = {"donchian55": "Donchian", "ema20_50": "EMA 20/50"}
#: cr_signals status -> decisions status
DECISION_STATUS = {"filled": "filled", "vetoed": "vetoed", "skipped": "blocked", "failed": "error"}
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
Funding = Callable[[str], "tuple[float, float] | None"]          # symbol -> (funding rate per interval, mark price)


@dataclass
class Market:
    bars: Bars
    quote: Quote
    lot: LotSize
    funding: Funding | None = None


@dataclass
class EvalResult:
    run_id: str | None
    status: str
    signals: int = 0
    note: str | None = None


def desk_status(cfg: CryptoConfig, now: datetime, configured: bool) -> dict[str, Any]:
    """The crypto desk in the shape of an Indian desk's schedule (Floor, Live and Desks list it with them).
    Crypto trades around the clock, so it is always in session; it reads each bar shortly after it closes."""
    step = TF[cfg.timeframe]
    nxt = last_closed_bar(cfg, now) + 2 * step + timedelta(seconds=cfg.settle_seconds)
    active = cfg.enabled and configured
    return {
        "desk_key": DESK_KEY, "name": DESK_NAME, "instrument": "futures", "enabled": active,
        "timeframe": cfg.timeframe, "session_open": "00:00", "session_close": "24:00", "last_entry": "24:00",
        "square_off": "—", "trading_day": True, "in_session": active, "entries_open": active,
        "next_scan_at": nxt.astimezone(IST).isoformat() if active else None, "watchlist": list(cfg.symbols),
        "analyst_agent": "crypto-analyst" if cfg.use_agents else None, "external": True, "exchange": EXCHANGE,
        "page": "/crypto",
    }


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
            c.execute(text("insert into scan_runs (id, mode, desk_key, bar_ts) values (cast(:id as uuid), 'live', :d, :b)"),
                      {"id": run_id, "d": DESK_KEY, "b": bar_ts})
        self._trace = ScanTrace()
        self._cfg_version = config_version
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
                self._trace.step("fetch", "ok", f"{len(bars)} {cfg.timeframe} bars to {bar_ts:%m-%d %H:%M} UTC, "
                                 f"close {bars['close'].iloc[-1]:g}", symbol=sym)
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
        self._trace_rule(sym, strat, st, pos)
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
                self._enter(cfg, snap, sid, sym, strat, st, frames, now, run_id=run_id, bar_ts=bar_ts)
        return made

    def _trace_rule(self, sym: str, strat: str, st: RuleState, pos) -> None:
        name, d = RULE_NAME.get(strat, strat), st.detail
        levels = (f"channel {d.get('channel_low', 0):g} to {d.get('channel_high', 0):g}" if strat == "donchian55"
                  else f"EMAs {d.get('ema_fast', 0):g} / {d.get('ema_slow', 0):g}")
        if pos is not None:
            ends = st.exits(pos["side"])
            held = "long" if pos["side"] == "BUY" else "short"
            text_ = f"{name}: exit signal, closing the {held}" if ends else f"{name}: holding {held} ({levels})"
            self._trace.step("setup", "hit" if ends else "info", text_, symbol=sym)
        elif st.entry:
            self._trace.step("setup", "hit", f"{name}: {'long' if st.entry == 'BUY' else 'short'} signal ({levels})",
                             symbol=sym)
        else:
            self._trace.step("setup", "miss", f"{name}: no fresh signal ({levels})", symbol=sym)

    # ------------------------------------------------------------------ entries
    def _enter(self, cfg: CryptoConfig, snap, sid: str, sym: str, strat: str, st: RuleState,
               frames: dict[str, pd.DataFrame], now: datetime, *, run_id: str | None = None,
               bar_ts: datetime | None = None) -> None:
        equity = cfg.capital_usdt + self._realized(strat)
        lot = (self.market.lot(sym) if self.market else None) or 0.001
        dec = _Dec(self, cfg, sid, run_id, bar_ts or now, sym, strat, st, lot, now)
        lost_today = -min(0.0, self._realized(strat, since=now.astimezone(UTC).replace(hour=0, minute=0, second=0,
                                                                                         microsecond=0)))
        if lost_today >= cfg.capital_usdt * cfg.daily_loss_pct / 100:
            why = f"daily loss stop: {lost_today:,.2f} USDT lost today"
            dec.open(st.close, 0, "blocked", gate=_gate("block", 0, why, daily_loss=False))
            self._decide(sid, "skipped", why)
            return
        q = self.market.quote(sym)
        long = st.entry == "BUY"
        fill = _fill_price(q, long, cfg.half_spread_pct) if q else None
        if fill is None:
            dec.open(st.close, 0, "error", gate=_gate("block", 0, "no quote to fill at", quote=False))
            self._decide(sid, "failed", "no quote to fill at")
            return
        risk_unit = (fill - st.stop) if long else (st.stop - fill)
        if not risk_unit > 0:
            why = f"price already through the stop ({fill:g} vs {st.stop:g})"
            dec.open(fill, 0, "blocked", gate=_gate("block", 0, why, stop_distance=False))
            self._decide(sid, "skipped", why)
            return
        qty = min(equity * cfg.risk_per_trade_pct / 100 / risk_unit, equity * cfg.max_leverage / fill)
        dec.open(fill, _lots(qty, lot), "reviewing", features={"equity_usdt": round(equity, 2),
                                                               "risk_usdt": round(qty * risk_unit, 2)})
        review, mult = self._review(cfg, snap, sym, strat, st, fill, qty, equity, frames, now,
                                    decision_id=sid if dec.exists else None)
        if mult <= 0:
            self._decide(sid, "vetoed", review.get("note") or "rejected", review)
            dec.update(status="vetoed", review=_review_record(review))
            return
        qty = math.floor(qty * mult / lot + 1e-9) * lot
        if qty < lot:
            why = f"size rounds to zero (one step of {lot:g} risks {lot * risk_unit:,.2f} USDT)"
            self._decide(sid, "skipped", why, review)
            dec.update(status="blocked", review=_review_record(review), gate=_gate("block", 0, why, size=False))
            return
        lots = _lots(qty, lot)
        with self.engine.begin() as c:
            pid = str(c.execute(text("""
                insert into cr_positions (signal_id, strategy, symbol, side, qty, entry_price, entry_at, initial_stop,
                                          stop, last_price, last_at)
                values (cast(:sid as uuid), :st, :sym, :side, :q, :px, :at, :stop, :stop, :px, :at) returning id"""),
                {"sid": sid, "st": strat, "sym": sym, "side": st.entry, "q": qty, "px": fill, "at": now,
                 "stop": st.stop}).scalar_one())
            c.execute(text("""
                insert into positions (id, mode, book, desk_key, decision_id, symbol, exchange, side, qty, entry_price,
                  stop, target, opened_at, last_price, last_price_at, instrument, underlying, multiplier,
                  initial_stop, best_price)
                values (cast(:id as uuid), 'live', 'crypto', :desk, cast(:dec as uuid), :sym, :ex, :side, :lots, :px,
                  :stop, null, :at, :px, :at, 'futures', :sym, :mult, :stop, :px)"""),
                {"id": pid, "desk": DESK_KEY, "dec": sid if dec.exists else None, "sym": sym, "ex": EXCHANGE,
                 "side": st.entry, "lots": lots, "px": fill, "stop": st.stop, "at": now,
                 "mult": _multiplier(lot, cfg)})
        self._decide(sid, "filled", f"{st.entry} {qty:g} @ {fill:g}", review)
        dec.update(status="filled", final_qty=lots, position_id=pid, review=_review_record(review),
                   gate=_gate("allow", lots, None))
        self._emit({"event": "entry", "position_id": pid, "strategy": strat, "symbol": sym, "side": st.entry,
                    "qty": qty, "price": fill, "stop": st.stop})

    def _review(self, cfg, snap, sym, strat, st: RuleState, fill, qty, equity, frames, now,
                decision_id: str | None = None) -> tuple[dict, float]:
        """The Crypto Analyst's verdict as (review record, size multiplier); 1.0 when review is off or unavailable."""
        if not cfg.use_agents or self.reviewer is None or snap is None:
            return {"mode": "rules", "note": "agent review is off"}, 1.0
        facts = self._facts(cfg, sym, strat, st, fill, qty, equity, frames, now)
        step = self.reviewer.review_signal(snap, "crypto-analyst", facts, label=f"reviewing {st.entry} {sym}",
                                           decision_id=decision_id)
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
        """Charge funding that has come due, mark open positions and close those whose stop is hit. Returns how many
        closed."""
        closed = 0
        if cfg.funding:
            self.settle_funding(cfg, now)
        for p in self._open_all():
            q = self.market.quote(p["symbol"])
            ltp = _num(q.get("ltp")) if q else None
            if not ltp:
                continue
            with self.engine.begin() as c:
                c.execute(text("update cr_positions set last_price = :p, last_at = :t where id = :id"),
                          {"p": ltp, "t": now, "id": p["id"]})
                better = "greatest" if p["side"] == "BUY" else "least"
                c.execute(text(f"""update positions set last_price = :p, last_price_at = :t,
                                   best_price = {better}(coalesce(best_price, entry_price), :p)
                                   where id = :id and closed_at is null"""), {"p": ltp, "t": now, "id": p["id"]})
            stop = float(p["stop"])
            if (ltp <= stop) if p["side"] == "BUY" else (ltp >= stop):
                closed += bool(self._close(cfg, p, "stop", now, quote=q))
        return closed

    def settle_funding(self, cfg: CryptoConfig, now: datetime) -> int:
        """Book each funding settlement an open position was held through (entered before it, still open at it),
        at the exchange's current rate: longs pay rate x notional at the mark, shorts receive it (and the reverse
        when the rate is negative). Settlements missed while the firm was down are booked at the current rate."""
        if self.market is None or self.market.funding is None:
            return 0
        booked = 0
        rates: dict[str, tuple[float, float] | None] = {}
        for p in self._open_all():
            due = [t for t in _settlements(cfg, p["entry_at"], now) if t > p["entry_at"]]
            if not due:
                continue
            with self.engine.connect() as c:
                done = {r[0] for r in c.execute(text("select settled_at from cr_funding where position_id = :id"),
                                                {"id": p["id"]})}
            due = [t for t in due if t not in done]
            if not due:
                continue
            sym = p["symbol"]
            if sym not in rates:
                try:
                    rates[sym] = self.market.funding(sym)
                except Exception:  # a missing rate waits for the next minute
                    log.warning("Crypto: no funding rate for %s", sym, exc_info=True)
                    rates[sym] = None
            fr = rates[sym]
            if fr is None:
                continue
            rate, mark = fr
            qty, sign = float(p["qty"]), (1 if p["side"] == "BUY" else -1)
            amount = round(-sign * rate * qty * mark, 8)
            with self.engine.begin() as c:
                for t in due:
                    r = c.execute(text("""insert into cr_funding (position_id, settled_at, rate, mark_price, amount)
                                          values (:id, :t, :r, :m, :a) on conflict do nothing returning id"""),
                                  {"id": p["id"], "t": t, "r": rate, "m": mark, "a": amount}).first()
                    if r is not None:
                        c.execute(text("update cr_positions set funding = funding + :a where id = :id"),
                                  {"a": amount, "id": p["id"]})
                        booked += 1
        return booked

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
        with self.engine.connect() as c:   # funding booked so far (the row passed in may predate the last one)
            funding = float(c.execute(text("select funding from cr_positions where id = :id"),
                                      {"id": p["id"]}).scalar_one() or 0)
        net = gross - fees + funding
        with self.engine.begin() as c:
            c.execute(text("""update cr_positions set status = 'closed', exit_price = :px, exit_at = :t, exit_reason = :r,
                              gross_pnl = :g, fees = :f, net_pnl = :n, last_price = :px, last_at = :t
                              where id = :id and status = 'open'"""),
                      {"px": px, "t": now, "r": why, "g": round(gross, 4), "f": round(fees, 4), "n": round(net, 4),
                       "id": p["id"]})
            rate = cfg.usdt_inr
            c.execute(text("""update positions set closed_at = :t, exit_price = :px, exit_reason = :r, gross_pnl = :g,
                              charges = :f, net_pnl = :n, last_price = :px, last_price_at = :t
                              where id = :id and closed_at is null"""),   # charges: fees plus funding paid
                      {"px": px, "t": now, "r": why, "g": round(gross * rate, 2),
                       "f": round((fees - funding) * rate, 2), "n": round(net * rate, 2), "id": p["id"]})
        risk = abs(entry - float(p["initial_stop"])) * qty
        self._emit({"event": "exit", "position_id": str(p["id"]), "strategy": p["strategy"], "symbol": p["symbol"],
                    "side": p["side"], "qty": qty, "entry": entry, "price": px, "net_pnl": round(net, 2),
                    "funding": round(funding, 2),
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
                       coalesce(sum(net_pnl), 0) realized, coalesce(sum(fees), 0) fees,
                       coalesce(sum(funding), 0) funding
                from cr_positions where status = 'closed' group by strategy""")).mappings()}
        rules = []
        for strat in cfg.strategies:
            s = stats.get(strat, {"trades": 0, "wins": 0, "realized": 0, "fees": 0, "funding": 0})
            accrued = sum(float(p["funding"] or 0) for p in open_ if p["strategy"] == strat)
            unreal = sum(_unrealized(p) for p in open_ if p["strategy"] == strat)
            realized = float(s["realized"])
            rules.append({"strategy": strat, "capital": cfg.capital_usdt, "realized": round(realized, 2),
                          "unrealized": round(unreal, 2), "equity": round(cfg.capital_usdt + realized + unreal, 2),
                          "trades": int(s["trades"]), "wins": int(s["wins"]), "fees": round(float(s["fees"]), 2),
                          "funding": round(float(s["funding"]) + accrued, 2),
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
            if status == "no_data":   # re-read a minute later; keep the shared feed free of these
                c.execute(text("delete from scan_runs where id = cast(:id as uuid)"), {"id": run_id})
                return
            trace = getattr(self, "_trace", None)
            steps = trace.dump() if trace is not None else []
            if error:
                steps.append({"ms": 0, "kind": "error", "outcome": "error", "text": error})
            entries = sum(1 for st in (states or {}).values() if st.get("entry"))
            c.execute(text("""update scan_runs set finished_at = now(), symbols = :sy, candidates = :ca, error = :e,
                              trace = cast(:t as jsonb), trace_summary = cast(:ts as jsonb)
                              where id = cast(:id as uuid)"""),
                      {"sy": len({k.split("/")[0] for k in (states or {})}), "ca": entries, "e": error,
                       "t": json.dumps(steps, default=str), "ts": json.dumps(summarize(steps)), "id": run_id})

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
    """Open P&L at the last mark, including funding booked so far (fees are charged at the close)."""
    last = float(p["last_price"] or p["entry_price"])
    entry, qty = float(p["entry_price"]), float(p["qty"])
    move = (last - entry) * qty if p["side"] == "BUY" else (entry - last) * qty
    return move + float(p.get("funding") or 0)


def _settlements(cfg: CryptoConfig, since: datetime, now: datetime) -> list[datetime]:
    """Funding settlement times in (since, now], at the configured UTC hours."""
    since, now = since.astimezone(UTC), now.astimezone(UTC)
    out, day = [], since.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= now:
        for h in sorted(set(cfg.funding_hours_utc)):
            t = day + timedelta(hours=h)
            if since < t <= now:
                out.append(t)
        day += timedelta(days=1)
    return out


def _sig(v: Any) -> Any:
    """Six significant figures, for readable features."""
    return float(f"{v:.6g}") if isinstance(v, float) else v


def _lots(qty: float, lot: float) -> int:
    return max(0, round(qty / lot))


def _multiplier(lot: float, cfg: CryptoConfig) -> float:
    """Rupees per 1-point move per lot: the shared ledger keeps USDT prices and rupee P&L."""
    return round(lot * cfg.usdt_inr, 4)


def _gate(action: str, qty: int, reason: str | None, **failed: bool) -> dict[str, Any]:
    checks = {"daily_loss": True, "quote": True, "stop_distance": True, "size": True, **failed}
    return {"action": action, "qty": qty, "reasons": [reason] if reason else [], "checks": checks}


def _review_record(review: dict) -> dict[str, Any]:
    """The desk's review record in the shared decisions shape ({mode, steps})."""
    if review.get("mode") != "agent":
        return {"mode": "rules", "steps": [], "note": review.get("note")}
    step = {k: review.get(k) for k in ("agent_key", "purpose", "outcome", "multiplier", "run_id")}
    return {"mode": "agent", "steps": [{**step, "note": review.get("note")}]}


class _Dec:
    """The shared-ledger decision for one entry signal (same id as the cr_signals row)."""

    def __init__(self, desk: CryptoDesk, cfg: CryptoConfig, sid: str, run_id: str | None, bar_ts: datetime, sym: str,
                 strat: str, st: RuleState, lot: float, now: datetime):
        self.desk, self.cfg, self.sid, self.run_id, self.bar_ts = desk, cfg, sid, run_id, bar_ts
        self.sym, self.strat, self.st, self.lot, self.now = sym, strat, st, lot, now
        self.exists = False

    def open(self, entry: float, lots: int, status: str, *, gate: dict | None = None,
             features: dict | None = None) -> None:
        st, cfg = self.st, self.cfg
        feats = {"rule": RULE_NAME.get(self.strat, self.strat), "reason": reason(self.strat, "enter", cfg),
                 "timeframe": cfg.timeframe, "signal_close": st.close, "atr": _sig(st.atr),
                 **{k: _sig(v) for k, v in st.detail.items()},
                 "lot_size": self.lot, "usdt_inr": cfg.usdt_inr, "currency": "USDT prices, rupee P&L",
                 **(features or {})}
        try:
            with self.desk.engine.begin() as c:
                r = c.execute(text("""
                    insert into decisions (id, mode, session_date, desk_key, scan_run_id, symbol, exchange, side, setup,
                      bar_ts, score, score_parts, features, entry, stop, target, proposed_qty, status, review, gate,
                      config_versions, instrument, underlying, multiplier)
                    values (cast(:id as uuid), 'live', :day, :desk,
                      (select id from scan_runs where id = cast(:run as uuid)), :sym, :ex, :side, :setup, :bar, 100,
                      cast(:parts as jsonb), cast(:f as jsonb), :entry, :stop, null, :q, :status,
                      cast(:rv as jsonb), cast(:gate as jsonb), cast(:cv as jsonb), 'futures', :sym, :mult)
                    on conflict do nothing returning id"""),
                    {"id": self.sid, "day": self.now.astimezone(IST).date(), "desk": DESK_KEY, "run": self.run_id,
                     "sym": self.sym, "ex": EXCHANGE, "side": st.entry, "setup": self.strat, "bar": self.bar_ts,
                     "parts": json.dumps({"rule": 100}), "f": json.dumps(feats, default=str), "entry": entry,
                     "stop": st.stop, "q": lots, "status": status, "rv": json.dumps({"mode": "rules", "steps": []}),
                     "gate": json.dumps(gate) if gate else None,
                     "cv": json.dumps({"crypto": self.desk._cfg_version} if getattr(self.desk, "_cfg_version", None)
                                      else {}),
                     "mult": _multiplier(self.lot, cfg)}).first()
            self.exists = r is not None
        except Exception:   # the shared view must never stop the desk
            log.exception("could not record the crypto decision %s", self.sid)

    def update(self, **fields: Any) -> None:
        if not self.exists:
            return
        params = {k: json.dumps(v, default=str) if isinstance(v, dict) else v for k, v in fields.items()}
        sets = ", ".join(f"{k} = cast(:{k} as jsonb)" if isinstance(fields[k], dict)
                         else f"{k} = cast(:{k} as uuid)" if k == "position_id" else f"{k} = :{k}" for k in fields)
        try:
            with self.desk.engine.begin() as c:
                c.execute(text(f"update decisions set {sets} where id = cast(:id as uuid)"), {**params, "id": self.sid})
        except Exception:
            log.exception("could not update the crypto decision %s", self.sid)
