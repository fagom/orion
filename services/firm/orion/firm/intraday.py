"""The intraday engine: scan → score → agent review → risk gate → paper fill → monitor.

One code path for live trading and replay, and for every instrument a desk can
trade (cash equities, futures in lots). Only the MarketData, the ledger and the
source of contract months differ. Each scan loads a config snapshot once and
stamps its versions on every decision it makes. Each desk is its own book:
daily loss, trade count and position limits apply per desk.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from orion.config.schema import SETUP_KINDS
from orion.config.snapshot import Snapshot
from orion.data.sectors import sector_of
from orion.data.candles import interval_delta
from orion.firm.exits import manage
from orion.firm.instruments import ExpirySource, OptionPicker, Tradable, resolve
from orion.firm.ledger import PositionRow
from orion.firm.market import MarketData
from orion.firm.review import ReviewContext, Reviewer
from orion.paper.charges import round_trip
from orion.config.schema import REVERSION_SETUPS
from orion.quant.context import day_change_pct, index_state, rs_allowed, trend_allowed
from orion.quant.regime import htf_alignment, read_regime, regime_fit, reversion_fit
from orion.quant.scoring import score, size, too_small_reason
from orion.quant.setups import Candidate, detect
from dataclasses import replace as dc_replace
from orion.risk.gate import ProposedTrade, evaluate


def _hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


@dataclass
class ScanResult:
    scan_id: str
    symbols: int
    candidates: int
    decisions: list[str]
    errors: list[str]


def entries_closed(snap: Snapshot, desk_key: str, now: datetime, halt_reason: str | None) -> str | None:
    """Why no new entry can be taken right now (the risk gate will block it), or None."""
    if not snap.firm.trading_enabled:
        return "firm kill switch is on"
    if halt_reason:
        return f"trading halted for today ({halt_reason})"
    ses = snap.session(desk_key)
    open_t = datetime.combine(now.date(), _hhmm(ses.open), now.tzinfo)
    if now < open_t + timedelta(minutes=snap.risk.no_trade_after_open_min):
        return "before the first allowed entry"
    if now > datetime.combine(now.date(), _hhmm(ses.last_entry), now.tzinfo):
        return f"after the last entry time ({ses.last_entry})"
    return None


def desk_setup(cfg, setup_key: str, desk):
    """The setup's config with this desk's stop/target overrides applied."""
    update = {}
    if desk.stop_atr is not None:  # structure setups put the stop beyond the structure: no ATR override
        field = {"orb": "max_stop_atr", "ema_pullback": "stop_atr"}.get(setup_key)
        if field:
            update[field] = desk.stop_atr
    if desk.target_r is not None and "target_r" in type(cfg).model_fields:
        update["target_r"] = desk.target_r
    return cfg.model_copy(update=update) if update else cfg


def group_of(snap: Snapshot):
    """Risk-gate grouping for an open position: equity sector, or the contract's commodity group."""
    def fn(p: PositionRow) -> str:
        if p.instrument == "options" and p.underlying:
            return f"options:{p.underlying}"
        if p.instrument == "futures" and p.underlying and p.underlying.upper() in snap.contracts:
            return snap.contracts[p.underlying.upper()].group
        return sector_of(p.underlying or p.symbol)
    return fn


class IntradayEngine:
    def __init__(self, ledger, market: MarketData, reviewer: Reviewer | None = None,
                 expiries: ExpirySource | None = None, option_picker: OptionPicker | None = None,
                 on_activity=None, on_trade=None):
        self.on_activity = on_activity  # on_activity(f"desk:{key}", text | None)
        self.on_trade = on_trade  # on_trade(event dict) after a paper entry or a full exit

        self.ledger = ledger
        self.market = market
        self.reviewer = reviewer
        self.expiries = expiries
        self.option_picker = option_picker

    # ------------------------------------------------------------------ scan
    def scan(self, snap: Snapshot, desk_key: str, now: datetime) -> ScanResult:
        desk = snap.desks[desk_key]
        scan_id = self.ledger.start_scan(desk_key, now)
        errors: list[str] = []
        found: list[tuple[Candidate, Any, dict, float, Tradable]] = []

        if self.on_activity:
            self.on_activity(f"desk:{desk_key}", f"scanning {len(desk.watchlist)} instruments")
        if desk.enabled and desk.book == "intraday" and snap.routines.scanner_enabled:
            ctx = None
            if desk.market_index and (desk.index_filter or desk.relative_strength or desk.reversion_range_only):
                try:
                    ctx = self.index_context(snap, desk_key, now)
                except Exception as e:
                    errors.append(f"{desk.market_index} (market context): {e}")
            for name in desk.watchlist:
                try:
                    found.extend(self._candidates_for(snap, desk_key, name, now, ctx))
                except Exception as e:  # one bad symbol must not stop the scan
                    errors.append(f"{name}: {e}")

        found.sort(key=lambda f: f[1].total, reverse=True)  # best candidates claim capacity first
        decisions = []
        for cand, sc, regime, htf, tradable in found:
            try:  # one bad candidate (no contract, no price) must not stop the scan
                did = self._decide(snap, desk_key, cand, sc, regime, htf, tradable, now, scan_id)
            except Exception as e:
                errors.append(f"{cand.symbol} {cand.setup}: {e}")
                continue
            if did:
                decisions.append(did)

        self.ledger.finish_scan(scan_id, symbols=len(desk.watchlist), candidates=len(found),
                                error="; ".join(errors)[:2000] or None)
        if self.on_activity:
            self.on_activity(f"desk:{desk_key}", None)
        return ScanResult(scan_id, len(desk.watchlist), len(found), decisions, errors)

    def index_context(self, snap: Snapshot, desk_key: str, now: datetime):
        desk = snap.desks[desk_key]
        bars = self.market.bars(desk.market_index, "NSE_INDEX" if desk.exchange != "BSE" else "BSE_INDEX",
                                desk.timeframe, now, 2)
        if bars.empty or bars.index[-1].date() != now.date():
            raise ValueError("no index bars for today")
        return index_state(bars, snap.session(desk_key).open, desk.index_or_minutes)

    def _candidates_for(self, snap: Snapshot, desk_key: str, name: str, now: datetime, ctx=None):
        desk = snap.desks[desk_key]
        tradable = resolve(snap, desk, name, now, self.expiries)
        if tradable is None:
            raise ValueError("no tradable contract (missing contract spec or contract months)")
        bars = self.market.bars(tradable.symbol, tradable.exchange, desk.timeframe, now, snap.routines.history_days)
        if bars.empty or bars.index[-1].date() != now.date():
            return []
        htf_bars = self.market.bars(tradable.symbol, tradable.exchange, desk.htf_timeframe, now,
                                    snap.routines.history_days * 4)
        reg = read_regime(bars)
        session = snap.session(desk_key)
        out = []
        for setup_key in desk.setups:
            cfg = snap.setups.get(setup_key) if setup_key in SETUP_KINDS else None
            if cfg is None:
                continue
            cfg = desk_setup(cfg, setup_key, desk)
            cand = detect(setup_key, bars, tradable.symbol, tradable.exchange, cfg, session.open)
            if cand is None:
                continue
            reverting = setup_key in REVERSION_SETUPS
            if desk.market_index and (desk.index_filter or desk.relative_strength or desk.reversion_range_only):
                if ctx is None:  # context required but unavailable: stand aside rather than trade blind
                    continue
                stock_chg = day_change_pct(bars)
                if reverting:
                    if desk.reversion_range_only and ctx.state != "range":
                        continue
                else:
                    if desk.index_filter and not trend_allowed(ctx, cand.side):
                        continue
                    if desk.relative_strength and not rs_allowed(stock_chg, ctx.day_change_pct, cand.side):
                        continue
                cand = dc_replace(cand, features={**cand.features, "index_state": ctx.state,
                                               "index_change_pct": round(ctx.day_change_pct, 2),
                                               "stock_change_pct": round(stock_chg, 2)})
            align = 50.0 if reverting else htf_alignment(htf_bars, cand.side)
            fit = reversion_fit(reg.regime, cand.side) if reverting else regime_fit(reg.regime, cand.side)
            sc = score(snap.scoring, setup_quality=cand.quality, regime_fit=fit, htf_alignment=align)
            if sc.total < snap.scoring.score_threshold:
                continue
            regime = {"regime": reg.regime, "adx": _r(reg.adx), "ema20": _r(reg.ema_fast), "ema50": _r(reg.ema_slow)}
            recent = [
                {"t": ts.strftime("%H:%M"), "o": r.open, "h": r.high, "l": r.low, "c": r.close, "v": int(r.volume)}
                for ts, r in bars.tail(12).iterrows()
            ]
            out.append((cand, sc, {**regime, "recent_bars": recent}, align, tradable))
        return out

    # -------------------------------------------------------------- decide
    def _option_trade(self, snap: Snapshot, desk_key: str, cand: Candidate, tradable: Tradable,
                      now: datetime) -> tuple[Candidate, Tradable, float] | None:
        """Map an index signal to the option to buy: a call for long signals, a put for short ones.
        The index stop and target become premium levels via delta, capped by the desk's premium stop."""
        if self.option_picker is None:
            raise ValueError("options desk without an option picker")
        desk = snap.desks[desk_key]
        oc = self.option_picker.pick(tradable.underlying, cand.side, cand.entry, now, desk)
        if oc is None:
            raise ValueError(f"no {cand.side} option contract for {tradable.underlying} (expiry/strike unavailable)")
        px = self.market.fill_price(oc.symbol, oc.exchange, now, side="BUY")
        if px is None or px <= 0:
            raise ValueError(f"no price for {oc.symbol}")
        if not getattr(self.market, "fills_at_quote", False):
            px = px * (1 + snap.paper.options_half_spread_pct / 100)
        stop_move = oc.delta * abs(cand.entry - cand.stop)
        target_move = oc.delta * abs(cand.target - cand.entry)
        floor = px * (1 - desk.option_max_premium_loss_pct / 100)
        premium_stop = max(px - stop_move, floor)
        premium_target = px + target_move
        features = {**cand.features, "index": tradable.underlying, "index_side": cand.side,
                    "index_entry": cand.entry, "index_stop": cand.stop, "index_target": cand.target,
                    "option_type": oc.option_type, "strike": oc.strike, "expiry": oc.expiry.isoformat(),
                    "days_to_expiry": (oc.expiry - now.date()).days, "delta": round(oc.delta, 3),
                    "lot_size": oc.lot_size}
        option_cand = dc_replace(cand, symbol=oc.symbol, exchange=oc.exchange, side="BUY", entry=round(px, 2),
                                 stop=round(premium_stop, 2), target=round(premium_target, 2), features=features)
        option_tradable = Tradable(tradable.underlying, oc.symbol, oc.exchange, "options", oc.lot_size,
                                   f"options:{tradable.underlying}", oc.expiry)
        return option_cand, option_tradable, round(px, 2)

    def _decide(self, snap: Snapshot, desk_key: str, cand: Candidate, sc, regime: dict, htf: float,
                tradable: Tradable, now: datetime, scan_id: str) -> str | None:
        fill_override: float | None = None
        if tradable.instrument == "options":
            cand, tradable, fill_override = self._option_trade(snap, desk_key, cand, tradable, now)
        capital = snap.desk_capital(desk_key)
        qty = size(snap.risk, capital, cand.entry, cand.stop, multiplier=tradable.multiplier,
                   instrument=tradable.instrument)
        desk = snap.desks[desk_key]
        agent_keys = [k for k in (desk.analyst_agent,) if k]
        recent_bars = regime.pop("recent_bars")
        rec = {
            "session_date": now.date(), "desk_key": desk_key, "scan_run_id": scan_id, "symbol": cand.symbol,
            "exchange": cand.exchange, "side": cand.side, "setup": cand.setup, "bar_ts": cand.bar_ts,
            "score": sc.total, "score_parts": sc.as_dict(), "features": {**cand.features, "regime": regime,
                                                                       "htf_alignment": htf},
            "entry": cand.entry, "stop": cand.stop, "target": cand.target, "proposed_qty": qty,
            "status": "reviewing", "config_versions": snap.versions_for(desk_key, agent_keys),
            "instrument": tradable.instrument, "underlying": tradable.underlying, "multiplier": tradable.multiplier,
        }
        decision_id = self.ledger.insert_decision(rec)
        if decision_id is None:
            return None  # this setup already fired for this contract today
        if qty < 1:  # recorded (not dropped) so the desk's signals stay visible
            reason = too_small_reason(snap.risk, capital, cand.entry, cand.stop, tradable.multiplier,
                                      tradable.instrument)
            self.ledger.update_decision(
                decision_id, status="blocked", final_qty=0,
                review={"approved": False, "mode": "deterministic", "multiplier": 0.0, "steps": [{
                    "agent_key": None, "purpose": "sizing", "outcome": "reject", "multiplier": 0.0,
                    "note": f"Agents not consulted: {reason}", "run_id": None}]},
                gate={"action": "block", "qty": 0, "reasons": [reason], "checks": {"position_size": False}})
            return decision_id

        groups = group_of(snap)
        book = self.ledger.book_state(now.date(), capital, desk_key, groups)
        ctx = ReviewContext(cand, desk_key, sc.as_dict(), regime, htf, qty, recent_bars, book.day_pnl,
                            len(book.open_positions), capital, now, instrument=tradable.instrument,
                            multiplier=tradable.multiplier, contract_expiry=tradable.expiry)

        # 1. agents (skipped when the gate would refuse the trade anyway: no LLM spend on impossible trades)
        closed_reason = entries_closed(snap, desk_key, now, self.ledger.day_halt(now.date()))
        if closed_reason:
            from orion.firm.review import ReviewOutcome, ReviewStep
            outcome = ReviewOutcome(True, 1.0, "deterministic", [ReviewStep(
                None, "precheck", "skipped", 1.0, f"Agents not consulted: {closed_reason}")])
        elif self.reviewer is not None:
            outcome = self.reviewer.review(snap, ctx, decision_id)
        else:
            from orion.firm.review import ReviewOutcome, ReviewStep
            ok = sc.total >= snap.scoring.strict_threshold
            outcome = ReviewOutcome(ok, 1.0 if ok else 0.0, "deterministic", [ReviewStep(
                None, "deterministic", "approve" if ok else "reject", 1.0 if ok else 0.0,
                "No agent reviewer attached; " + ("strict threshold met" if ok else "strict threshold not met"))])
        review = outcome.as_dict()
        if not outcome.approved:
            self.ledger.update_decision(decision_id, status="vetoed", review=review, final_qty=0)
            return decision_id
        reviewed_qty = math.floor(qty * outcome.multiplier)
        if reviewed_qty < 1:  # e.g. "reduce ×0.5" on a single lot: the agents' reduction removed the trade
            review["steps"].append({"agent_key": None, "purpose": "sizing", "outcome": "reject", "multiplier": 0.0,
                                    "note": f"Reduced {qty} × {outcome.multiplier:g} rounds to zero "
                                            f"{'lots' if tradable.instrument == 'futures' else 'shares'}",
                                    "run_id": None})
            self.ledger.update_decision(decision_id, status="vetoed", review=review, final_qty=0)
            return decision_id

        # 2. deterministic risk gate (final)
        book = self.ledger.book_state(now.date(), capital, desk_key, groups)
        trade = ProposedTrade(cand.symbol, cand.side, reviewed_qty, cand.entry, cand.stop, tradable.multiplier,
                              tradable.instrument, tradable.group)
        gate = evaluate(trade, book, snap.risk, snap.firm, snap.session(desk_key), now,
                        halt_reason=self.ledger.day_halt(now.date()))
        gate_d = gate.as_dict()
        if gate.action != "allow" and self.reviewer is not None:
            note = self.reviewer.explain_gate(snap, ctx, decision_id, gate_d)
            if note:
                review["steps"].append(note.__dict__)
        if gate.action == "block":
            self.ledger.update_decision(decision_id, status="blocked", review=review, gate=gate_d, final_qty=0)
            return decision_id

        # 3. paper fill
        if fill_override is not None:
            fill = fill_override  # options: priced (ask, or open + half-spread) when the contract was picked
        else:
            px = self.market.fill_price(cand.symbol, cand.exchange, now, side=cand.side)
            if px is None:
                self.ledger.update_decision(decision_id, status="error", review=review, gate=gate_d, final_qty=0)
                return decision_id
            slip = px * snap.paper.slippage_bps / 10_000
            fill = round(px + slip if cand.side == "BUY" else px - slip, 2)
        position_id = str(uuid.uuid4())
        self.ledger.open_position(PositionRow(
            id=position_id, desk_key=desk_key, decision_id=decision_id, symbol=cand.symbol,
            exchange=cand.exchange, side=cand.side, qty=gate.qty, entry_price=fill, stop=cand.stop,
            target=cand.target, opened_at=now, last_price=fill, instrument=tradable.instrument,
            underlying=tradable.underlying, multiplier=tradable.multiplier,
        ))
        self.ledger.update_decision(decision_id, status="filled", review=review, gate=gate_d, final_qty=gate.qty,
                                    position_id=position_id)
        self._emit({"event": "entry", "desk_key": desk_key, "desk": snap.desks[desk_key].name,
                    "symbol": cand.symbol, "side": cand.side, "qty": gate.qty, "instrument": tradable.instrument,
                    "price": fill, "stop": cand.stop, "target": cand.target, "setup": cand.setup,
                    "decision_id": decision_id})
        return decision_id

    def _emit(self, event: dict) -> None:
        if self.on_trade is None:
            return
        try:
            self.on_trade(event)
        except Exception:  # alerts must never break trading
            pass

    # ------------------------------------------------------------- monitor
    def monitor(self, snap: Snapshot, now: datetime) -> list[str]:
        """Manage open positions: stop, target, breakeven, partial, trail, time stop, square-off.
        Returns the ids of positions closed in full."""
        open_ = self.ledger.open_positions()
        if not open_:
            return []
        marks = self.market.marks([(p.symbol, p.exchange, p.opened_at) for p in open_], now)
        closed = []
        for p in open_:
            desk = snap.desks.get(p.desk_key)
            square_t = snap.session(p.desk_key).square_off if desk else snap.paper.square_off_time
            square_off = now.time() >= _hhmm(square_t)
            mark = marks.get(p.symbol)
            if mark is None and not square_off:
                continue
            high, low, last = mark if mark else (p.last_price, p.last_price, p.last_price)
            bar = interval_delta(desk.timeframe) if desk else timedelta(minutes=5)
            act = manage(p, high, low, last, desk, now, square_off, bar)
            long = p.side == "BUY"
            slip = snap.paper.slippage_bps / 10_000
            if p.instrument == "options":  # selling at the bid: half the spread below the last price
                slip += snap.paper.options_half_spread_pct / 100
            if act.partial:
                q, level = act.partial
                px = round(level * (1 - slip) if p.instrument == "options" else level, 2)
                self._book_partial(snap, p, q, px, now)
                p = dc_replace(p, qty=p.qty - q, partial_done=True)
            if act.close:
                price, reason = act.close
                if reason == "target" and p.instrument != "options":
                    exit_px = price  # a resting limit order fills at its price
                elif reason == "target":
                    exit_px = price * (1 - slip)
                else:
                    exit_px = price * (1 - slip if long else 1 + slip)
                self._close(snap, p, round(exit_px, 2), reason, now)
                closed.append(p.id)
                continue
            if act.stop != p.stop or act.best != p.best_price or act.partial_done != p.partial_done:
                self.ledger.update_exit_state(p.id, stop=round(act.stop, 4), best_price=act.best,
                                              partial_done=act.partial_done)
            self.ledger.mark(p.id, last, now)
        return closed

    def _book_partial(self, snap: Snapshot, p: PositionRow, qty: int, exit_px: float, now: datetime) -> None:
        sign = 1 if p.side == "BUY" else -1
        gross = round(sign * (exit_px - p.entry_price) * qty * p.multiplier, 2)
        charges = round_trip(snap.paper, side=p.side, qty=qty, entry=p.entry_price, exit=exit_px,
                             multiplier=p.multiplier, instrument=p.instrument).total
        self.ledger.book_partial(p.id, qty, closed_at=now, exit_price=exit_px, exit_reason="partial",
                                 gross_pnl=gross, charges=charges, net_pnl=round(gross - charges, 2))

    def flatten(self, snap: Snapshot, now: datetime, reason: str = "kill_switch") -> list[str]:
        """Close every open position at the market (with slippage). Used by the account guard's hard stop."""
        open_ = self.ledger.open_positions()
        if not open_:
            return []
        marks = self.market.marks([(p.symbol, p.exchange, p.opened_at) for p in open_], now)
        closed = []
        for p in open_:
            slip = snap.paper.slippage_bps / 10_000 + (
                snap.paper.options_half_spread_pct / 100 if p.instrument == "options" else 0)
            last = (marks.get(p.symbol) or (None, None, p.last_price or p.entry_price))[2]
            long = p.side == "BUY"
            self._close(snap, p, round(last * (1 - slip if long else 1 + slip), 2), reason, now)
            closed.append(p.id)
        return closed

    def _close(self, snap: Snapshot, p: PositionRow, exit_px: float, reason: str, now: datetime) -> None:
        sign = 1 if p.side == "BUY" else -1
        gross = round(sign * (exit_px - p.entry_price) * p.qty * p.multiplier, 2)
        charges = round_trip(snap.paper, side=p.side, qty=p.qty, entry=p.entry_price, exit=exit_px,
                             multiplier=p.multiplier, instrument=p.instrument).total
        self.ledger.close_position(p.id, closed_at=now, exit_price=exit_px, exit_reason=reason, gross_pnl=gross,
                                   charges=charges, net_pnl=round(gross - charges, 2), last_price=exit_px)
        desk = snap.desks.get(p.desk_key)
        self._emit({"event": "exit", "desk_key": p.desk_key, "desk": desk.name if desk else p.desk_key,
                    "symbol": p.symbol, "side": p.side, "qty": p.qty, "instrument": p.instrument,
                    "price": exit_px, "entry": p.entry_price, "reason": reason,
                    "net_pnl": round(gross - charges, 2), "decision_id": p.decision_id})


def _r(x: float) -> float | None:
    return None if x != x else round(x, 2)  # NaN -> None
