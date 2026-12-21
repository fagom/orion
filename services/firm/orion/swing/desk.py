"""The post-results desk: a paper swing book in stock options.

    evening   download NSE's F&O bhavcopy -> find stocks whose results just landed -> pending signals
    09:20     buy the ATM monthly CE/PE of each signal at the ask (whole lots, within the stake and slots)
    every 15m mark open positions
    15:20     sell positions on their last session at the bid; charges as the paper broker books options

A signal is only ever traded on the first session after it; whatever is not filled by then is skipped
with a reason. The desk never places a real order.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

from orion.config.schema import PaperBrokerConfig, SwingConfig
from orion.paper.charges import round_trip
from orion.swing.bhav import BhavStore
from orion.swing.signals import Signal, find_signals

log = logging.getLogger("orion.swing")

HISTORY_SESSIONS = 250         # liquidity rank (60 sessions) and the 40-session chains of results days
ENTRY_WINDOW_MIN = 40          # transient quote failures are retried this long after the entry time
Quote = Callable[[str], "dict[str, Any] | None"]


def option_symbol(sym: str, expiry: date, strike: float, side: str) -> str:
    k = int(strike) if float(strike).is_integer() else strike
    return f"{sym}{expiry.strftime('%d%b%y').upper()}{k}{side}"


def add_sessions(d: date, n: int, is_trading_day: Callable[[date], bool]) -> date:
    """The n-th trading day after d (n = 0 gives d)."""
    out = d
    while n > 0:
        out += timedelta(days=1)
        if is_trading_day(out):
            n -= 1
    return out


@dataclass
class ScanResult:
    run_id: str | None
    status: str
    signals: int = 0
    note: str | None = None


class SwingDesk:
    def __init__(self, engine: Engine, store: BhavStore | None = None,
                 is_trading_day: Callable[[date], bool] | None = None):
        self.engine = engine
        self.store = store or BhavStore()
        self.is_trading_day = is_trading_day or (lambda d: d.weekday() < 5)

    # ------------------------------------------------------------ nightly scan
    def scanned(self, d: date) -> bool:
        with self.engine.connect() as c:
            return bool(c.execute(text("select 1 from sw_runs where trade_date = :d and status = 'succeeded' "
                                       "limit 1"), {"d": d}).first())

    def scan(self, cfg: SwingConfig, d: date, trigger: str = "schedule", config_version: int | None = None
             ) -> ScanResult:
        """Signals for trading day `d` from its bhavcopy. Idempotent per day; 'no_data' when NSE has not
        published the file yet (the caller retries)."""
        if self.scanned(d):
            return ScanResult(None, "succeeded", note="already scanned")
        with self.engine.begin() as c:
            run_id = str(c.execute(text("insert into sw_runs (trade_date, trigger, config_version) "
                                        "values (:d, :t, :v) returning id"),
                                   {"d": d, "t": trigger, "v": config_version}).scalar_one())
        try:
            if not self.store.fetch(d):
                self._finish(run_id, "no_data", note=f"no bhavcopy for {d} yet")
                return ScanResult(run_id, "no_data")
            self.store.backfill(d, HISTORY_SESSIONS)
            days = [x for x in self.store.days() if x <= d][-HISTORY_SESSIONS:]
            hist = [self.store.atm(x, cfg.min_days_to_expiry) for x in days]
            sigs = find_signals(hist, iv_crush_pct=cfg.iv_crush_pct, min_abs_z=cfg.min_abs_z,
                                liquidity_top=cfg.liquidity_top, calls_only=cfg.calls_only)
            self._save_signals(run_id, d, sigs)
            stocks = len(hist[-1]) if hist else 0
            self._finish(run_id, "succeeded", stocks=stocks, signals=len(sigs),
                         note=f"{len(days)} sessions of history")
            return ScanResult(run_id, "succeeded", len(sigs))
        except Exception as e:  # keep the runner alive; the run row says what broke
            log.exception("Post-results scan failed for %s", d)
            self._finish(run_id, "failed", error=f"{type(e).__name__}: {e}"[:500])
            return ScanResult(run_id, "failed", note=str(e))

    def _save_signals(self, run_id: str, d: date, sigs: list[Signal]) -> None:
        with self.engine.begin() as c:
            for s in sigs:
                c.execute(text("""
                    insert into sw_signals (run_id, trade_date, symbol, side, expiry, strike, option_symbol, lot,
                                            ref_price, z, iv_before, iv_after, liq_rank, future)
                    values (cast(:run as uuid), :d, :sym, :side, :exp, :k, :osym, :lot, :ref, :z, :ivb, :iva,
                            :rk, :f)
                    on conflict (trade_date, symbol) do nothing"""),
                    {"run": run_id, "d": d, "sym": s.symbol, "side": s.side, "exp": s.expiry, "k": s.strike,
                     "osym": option_symbol(s.symbol, s.expiry, s.strike, s.side),
                     "lot": int(s.lot) if s.lot else None, "ref": round(s.ref_price, 2), "z": s.z,
                     "ivb": round(s.iv_before, 4), "iva": round(s.iv_after, 4), "rk": s.liq_rank,
                     "f": round(s.future, 2)})

    def _finish(self, run_id: str, status: str, *, stocks: int = 0, signals: int = 0, note: str | None = None,
                error: str | None = None) -> None:
        with self.engine.begin() as c:
            c.execute(text("""update sw_runs set finished_at = now(), status = :s, stocks = :st, signals = :n,
                              notes = case when cast(:note as text) is null then notes
                                           else notes || jsonb_build_array(cast(:note as text)) end,
                              error = :e where id = cast(:id as uuid)"""),
                      {"s": status, "st": stocks, "n": signals, "note": note, "e": error, "id": run_id})

    # ------------------------------------------------------------ entries
    def fill(self, cfg: SwingConfig, now: datetime, quote: Quote) -> int:
        """Buy today's signals (from the previous trading day). Returns positions opened."""
        today = now.date()
        prev = today - timedelta(days=1)
        while not self.is_trading_day(prev):
            prev -= timedelta(days=1)
        with self.engine.begin() as c:   # anything older than the previous session missed its morning
            c.execute(text("update sw_signals set status = 'expired', status_reason = 'missed its entry session', "
                           "decided_at = now() where status = 'pending' and trade_date < :p"), {"p": prev})
            pending = c.execute(text("select * from sw_signals where status = 'pending' and trade_date = :p "
                                     "order by abs(z) desc"), {"p": prev}).mappings().all()
        if not pending:
            return 0
        open_n, cash = self._slots_and_cash(cfg)
        late = now >= datetime.combine(today, _hhmm(cfg.entry_time), now.tzinfo) + timedelta(minutes=ENTRY_WINDOW_MIN)
        opened = 0
        for s in pending:
            final, reason = True, None
            q = quote(s["option_symbol"]) or {}
            ltp, ask = _num(q.get("ltp")), _num(q.get("ask"))
            px = ask if ask > 0 else (ltp * (1 + cfg.half_spread_pct / 100) if ltp > 0 else 0)
            lot = int(s["lot"] or 0)
            if open_n >= cfg.max_positions:
                reason = f"all {cfg.max_positions} slots in use"
            elif px <= 0:
                final, reason = late, "no quote"
            elif not 0.5 <= (ltp or px) / float(s["ref_price"]) <= 2.0:
                reason = f"price moved too far from the signal ({ltp or px:.2f} vs {float(s['ref_price']):.2f})"
            elif px < 2.0:
                reason = f"premium too small (₹{px:.2f})"
            elif lot <= 0:
                reason = "lot size unknown"
            else:
                budget = min(cfg.stake_inr, cash)
                lots = math.floor(budget / (px * lot))
                if lots < 1:
                    reason = f"one lot costs ₹{px * lot:,.0f}, above the ₹{budget:,.0f} available"
                else:
                    exit_due = add_sessions(today, cfg.hold_sessions - 1, self.is_trading_day)
                    with self.engine.begin() as c:
                        c.execute(text("""
                            insert into sw_positions (signal_id, symbol, option_symbol, side, expiry, strike, lot,
                                                      lots, qty, entry_price, entry_at, exit_due, last_price, last_at)
                            values (:sid, :sym, :osym, :side, :exp, :k, :lot, :lots, :qty, :px, :at, :due, :px, :at)"""),
                                  {"sid": s["id"], "sym": s["symbol"], "osym": s["option_symbol"], "side": s["side"],
                                   "exp": s["expiry"], "k": s["strike"], "lot": lot, "lots": lots, "qty": lots * lot,
                                   "px": round(px, 2), "at": now, "due": exit_due})
                        c.execute(text("update sw_signals set status = 'filled', decided_at = now(), "
                                       "status_reason = :r where id = :id"),
                                  {"id": s["id"], "r": f"{lots} lot(s) at ₹{px:.2f}"})
                    open_n += 1
                    cash -= lots * lot * px
                    opened += 1
                    continue
            if final:
                with self.engine.begin() as c:
                    c.execute(text("update sw_signals set status = 'skipped', status_reason = :r, decided_at = now() "
                                   "where id = :id"), {"id": s["id"], "r": reason})
        return opened

    def _slots_and_cash(self, cfg: SwingConfig) -> tuple[int, float]:
        with self.engine.connect() as c:
            r = c.execute(text("""
                select count(*) filter (where status = 'open') as open_n,
                       coalesce(sum(entry_price * qty) filter (where status = 'open'), 0) as at_cost,
                       coalesce(sum(net_pnl) filter (where status = 'closed'), 0) as realised
                from sw_positions""")).mappings().one()
        return int(r["open_n"]), cfg.capital_inr + float(r["realised"]) - float(r["at_cost"])

    # ------------------------------------------------------------ exits and marks
    def exit_due(self, cfg: SwingConfig, paper: PaperBrokerConfig, now: datetime, quote: Quote) -> int:
        with self.engine.connect() as c:
            due = c.execute(text("select * from sw_positions where status = 'open' and exit_due <= :d"),
                            {"d": now.date()}).mappings().all()
        closed = 0
        for p in due:
            q = quote(p["option_symbol"]) or {}
            ltp, bid = _num(q.get("ltp")), _num(q.get("bid"))
            px = bid if bid > 0 else ltp * (1 - cfg.half_spread_pct / 100)
            if px <= 0:
                px = float(p["last_price"] or 0)   # no quote at all: book at the last mark rather than hold on
            self._close(p, round(px, 2), "time", now, paper)
            closed += 1
        return closed

    def _close(self, p, px: float, reason: str, now: datetime, paper: PaperBrokerConfig) -> None:
        entry, qty = float(p["entry_price"]), int(p["qty"])
        gross = round((px - entry) * qty, 2)
        charges = round_trip(paper, side="BUY", qty=qty, entry=entry, exit=px, instrument="options",
                             exchange="NFO").total
        with self.engine.begin() as c:
            c.execute(text("""update sw_positions set status = 'closed', exit_price = :px, exit_at = :at,
                              exit_reason = :r, gross_pnl = :g, charges = :ch, net_pnl = :n, last_price = :px,
                              last_at = :at where id = :id"""),
                      {"px": px, "at": now, "r": reason, "g": gross, "ch": charges, "n": round(gross - charges, 2),
                       "id": p["id"]})

    def mark(self, now: datetime, quote: Quote) -> int:
        with self.engine.connect() as c:
            rows = c.execute(text("select id, option_symbol from sw_positions where status = 'open'")).mappings().all()
        n = 0
        for p in rows:
            ltp = _num((quote(p["option_symbol"]) or {}).get("ltp"))
            if ltp > 0:
                with self.engine.begin() as c:
                    c.execute(text("update sw_positions set last_price = :p, last_at = :at where id = :id"),
                              {"p": ltp, "at": now, "id": p["id"]})
                n += 1
        return n

    # ------------------------------------------------------------ reporting
    def book(self, cfg: SwingConfig) -> dict[str, Any]:
        with self.engine.connect() as c:
            open_ = [dict(r) for r in c.execute(text(
                "select * from sw_positions where status = 'open' order by entry_at")).mappings()]
            closed = [dict(r) for r in c.execute(text(
                "select * from sw_positions where status = 'closed' order by exit_at desc limit 200")).mappings()]
            agg = c.execute(text("""select count(*) as n, coalesce(sum(net_pnl), 0) as net,
                                    count(*) filter (where net_pnl > 0) as wins,
                                    coalesce(sum(charges), 0) as charges
                                    from sw_positions where status = 'closed'""")).mappings().one()
        unreal = sum((float(p["last_price"] or p["entry_price"]) - float(p["entry_price"])) * p["qty"] for p in open_)
        at_cost = sum(float(p["entry_price"]) * p["qty"] for p in open_)
        realised = float(agg["net"])
        return {
            "capital": cfg.capital_inr, "cash": round(cfg.capital_inr + realised - at_cost, 2),
            "equity": round(cfg.capital_inr + realised + at_cost + unreal - at_cost, 2),
            "realised": round(realised, 2), "unrealised": round(unreal, 2), "charges": float(agg["charges"]),
            "trades": int(agg["n"]), "wins": int(agg["wins"]), "open": open_, "closed": closed,
        }


def _num(v) -> float:
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _hhmm(s: str):
    from datetime import time
    h, m = s.split(":")
    return time(int(h), int(m))
