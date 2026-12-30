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
from orion.data.recorder import is_stock
from orion.firm.exits import manage
from orion.firm.instruments import ExpirySource, OptionContract, OptionPicker, Tradable, option_group, resolve
from orion.firm.option_chain import ChainRow, ChainSource
from orion.firm.stock_checks import iv_reason, pre_signal_reason, realised_vol_pct
from orion.firm.ledger import PositionRow
from orion.firm.market import MarketData
from orion.firm.review import ReviewContext, Reviewer, ReviewStep
from orion.firm.trace import ScanTrace
from orion.paper.charges import round_trip
from orion.config.schema import REVERSION_SETUPS
from orion.quant.context import (day_change_pct, day_trend_allowed, index_state, prior_close, rs_allowed,
                                 trend_allowed, vol_percentile)
from orion.quant.regime import htf_alignment, read_regime, regime_fit, reversion_fit
from orion.quant.scoring import score, size, too_small_reason
from orion.quant.setups import Candidate, detect
from dataclasses import replace as dc_replace
from orion.risk.gate import ProposedTrade, evaluate


@dataclass
class Selection:
    """The option chosen for a signal (None: skip) and the steps that chose it."""
    contract: OptionContract | None
    row: ChainRow | None
    steps: list[ReviewStep]
    context: dict | None = None  # chain-level context (OI walls, PCR, IV), stored on the decision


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
            return option_group(p.underlying)
        if p.instrument == "futures" and p.underlying and p.underlying.upper() in snap.contracts:
            return snap.contracts[p.underlying.upper()].group
        return sector_of(p.underlying or p.symbol)
    return fn


class IntradayEngine:
    def __init__(self, ledger, market: MarketData, reviewer: Reviewer | None = None,
                 expiries: ExpirySource | None = None, option_picker: OptionPicker | None = None,
                 on_activity=None, on_trade=None, chains: ChainSource | None = None, bans=None):
        self.on_activity = on_activity  # on_activity(f"desk:{key}", text | None)
        self.on_trade = on_trade  # on_trade(event dict) after a paper entry or a full exit

        self.ledger = ledger
        self.market = market
        self.reviewer = reviewer
        self.expiries = expiries
        self.option_picker = option_picker
        self.chains = chains  # live option chains for the Options Strategist (None: fixed-offset picking)
        self.bans = bans  # NSE F&O ban list for stock checks (None: the check stands every stock aside)

    # ------------------------------------------------------------------ scan
    def scan(self, snap: Snapshot, desk_key: str, now: datetime) -> ScanResult:
        desk = snap.desks[desk_key]
        scan_id = self.ledger.start_scan(desk_key, now)
        errors: list[str] = []
        found: list[tuple[Candidate, Any, dict, float, Tradable]] = []
        trace = ScanTrace()

        if self.on_activity:
            self.on_activity(f"desk:{desk_key}", f"scanning {len(desk.watchlist)} instruments")
        if not desk.enabled:
            trace.step("context", "skip", "desk is disabled")
        elif desk.book != "intraday":
            trace.step("context", "skip", f"desk book is {desk.book}, not intraday")
        elif not snap.routines.scanner_enabled:
            trace.step("context", "skip", "scanner is turned off in routines")
        else:
            trace.step("context", "info", f"scanning {len(desk.watchlist)} instruments on {desk.timeframe} "
                                          f"(HTF {desk.htf_timeframe}); setups: {', '.join(desk.setups)}; "
                                          f"score threshold {snap.scoring.score_threshold:g}",
                       data={"watchlist": list(desk.watchlist), "timeframe": desk.timeframe,
                             "htf": desk.htf_timeframe, "setups": list(desk.setups),
                             "threshold": snap.scoring.score_threshold})
            ctx = None
            if desk.market_index and (desk.index_filter or desk.relative_strength or desk.reversion_range_only):
                try:
                    ctx = self.index_context(snap, desk_key, now)
                    trace.step("context", "ok", f"{desk.market_index} is {ctx.state}, "
                                                f"{ctx.day_change_pct:+.2f}% on the day",
                               data={"index": desk.market_index, "state": ctx.state,
                                     "day_change_pct": round(ctx.day_change_pct, 2)})
                except Exception as e:
                    errors.append(f"{desk.market_index} (market context): {e}")
                    trace.step("context", "error", f"{desk.market_index} market context unavailable: {e}; "
                                                   "setups that need it stand aside")
            for name in desk.watchlist:
                try:
                    found.extend(self._candidates_for(snap, desk_key, name, now, ctx, trace))
                except Exception as e:  # one bad symbol must not stop the scan
                    errors.append(f"{name}: {e}")
                    trace.step("error", "error", str(e)[:300], symbol=name)

        found.sort(key=lambda f: f[1].total, reverse=True)  # best candidates claim capacity first
        decisions = []
        for cand, sc, regime, htf, tradable in found:
            try:  # one bad candidate (no contract, no price) must not stop the scan
                did = self._decide(snap, desk_key, cand, sc, regime, htf, tradable, now, scan_id, trace)
            except Exception as e:
                errors.append(f"{cand.symbol} {cand.setup}: {e}")
                trace.step("error", "error", f"{cand.setup}: {str(e)[:300]}", symbol=tradable.underlying)
                continue
            if did:
                decisions.append(did)

        self.ledger.finish_scan(scan_id, symbols=len(desk.watchlist), candidates=len(found),
                                error="; ".join(errors)[:2000] or None, trace=trace.dump())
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

    def _candidates_for(self, snap: Snapshot, desk_key: str, name: str, now: datetime, ctx=None,
                        trace: ScanTrace | None = None):
        desk = snap.desks[desk_key]
        tr = trace or ScanTrace()
        tradable = resolve(snap, desk, name, now, self.expiries)
        if tradable is None:
            raise ValueError("no tradable contract (missing contract spec or contract months)")
        t0 = tr.ms()
        bars = self.market.bars(tradable.symbol, tradable.exchange, desk.timeframe, now, snap.routines.history_days)
        took = tr.ms() - t0
        last_ts = bars.index[-1] if not bars.empty else None
        fetched = {"symbol": tradable.symbol, "exchange": tradable.exchange, "interval": desk.timeframe,
                   "bars": len(bars), "last_bar": last_ts.isoformat() if last_ts is not None else None,
                   "took_ms": took, "main": True}
        if last_ts is None:
            tr.step("fetch", "empty", f"no {desk.timeframe} bars returned ({took} ms)", symbol=name, data=fetched)
            return []
        if last_ts.date() != now.date():
            tr.step("fetch", "stale", f"no {desk.timeframe} bars for today: last bar {last_ts:%d %b %H:%M} "
                                      f"({took} ms)", symbol=name, data=fetched)
            return []
        tr.step("fetch", "ok", f"{len(bars)} {desk.timeframe} bars to {last_ts:%H:%M} ({took} ms)",
                symbol=name, data=fetched)
        t0 = tr.ms()
        htf_bars = self.market.bars(tradable.symbol, tradable.exchange, desk.htf_timeframe, now,
                                    snap.routines.history_days * 4)
        htf_last = htf_bars.index[-1] if not htf_bars.empty else None
        tr.step("fetch", "ok" if htf_last is not None else "empty",
                f"{len(htf_bars)} {desk.htf_timeframe} bars"
                + (f" to {htf_last:%d %b %H:%M}" if htf_last is not None else "") + f" ({tr.ms() - t0} ms)",
                symbol=name, data={"interval": desk.htf_timeframe, "bars": len(htf_bars), "took_ms": tr.ms() - t0,
                                   "last_bar": htf_last.isoformat() if htf_last is not None else None})
        stock_rv = None
        if desk.instrument != "equity" and desk.exchange == "NFO" and is_stock(name):
            why_not = pre_signal_reason(desk, name, bars, now.date(), self.bans)
            if why_not:
                tr.step("filter", "reject", f"stock check: {why_not}", symbol=name)
                return []
            stock_rv = realised_vol_pct(htf_bars)
        reg = read_regime(bars)
        last_bar = bars.iloc[-1]
        tr.step("regime", "info", f"{reg.regime.replace('_', ' ')}, ADX {_r(reg.adx)}, close {_r(last_bar.close)}",
                symbol=name, data={"regime": reg.regime, "adx": _r(reg.adx), "ema20": _r(reg.ema_fast),
                                   "ema50": _r(reg.ema_slow), "bar": last_ts.strftime("%H:%M"),
                                   "o": _r(last_bar.open), "h": _r(last_bar.high), "l": _r(last_bar.low),
                                   "c": _r(last_bar.close)})
        session = snap.session(desk_key)
        out = []
        for setup_key in desk.setups:
            cfg = snap.setups.get(setup_key) if setup_key in SETUP_KINDS else None
            if cfg is None:
                tr.step("setup", "miss", f"{setup_key}: not configured", symbol=name, setup=setup_key)
                continue
            cfg = desk_setup(cfg, setup_key, desk)
            why: list[str] = []
            cand = detect(setup_key, bars, tradable.symbol, tradable.exchange, cfg, session.open, why)
            if cand is None:
                tr.step("setup", "miss", f"{setup_key}: {why[-1] if why else 'no setup on this bar'}",
                        symbol=name, setup=setup_key)
                continue
            if stock_rv is not None:
                cand.features["realised_vol_pct"] = round(stock_rv, 2)
            tr.step("setup", "hit", f"{setup_key} {cand.side} at {cand.entry:,.2f} (stop {cand.stop:,.2f}, "
                                    f"target {cand.target:,.2f}, quality {cand.quality:g})",
                    symbol=name, setup=setup_key, data={"side": cand.side, "entry": cand.entry, "stop": cand.stop,
                                                        "target": cand.target, "quality": cand.quality,
                                                        "features": cand.features})
            reverting = setup_key in REVERSION_SETUPS
            if desk.market_index and (desk.index_filter or desk.relative_strength or desk.reversion_range_only):
                if ctx is None:  # context required but unavailable: stand aside rather than trade blind
                    tr.step("filter", "reject", f"{setup_key}: stood aside, market context unavailable",
                            symbol=name, setup=setup_key)
                    continue
                stock_chg = day_change_pct(bars)
                if reverting:
                    if desk.reversion_range_only and ctx.state != "range":
                        tr.step("filter", "reject", f"{setup_key}: reversion only in a range day; "
                                                    f"{desk.market_index} is {ctx.state}", symbol=name, setup=setup_key)
                        continue
                else:
                    if desk.index_filter and not trend_allowed(ctx, cand.side):
                        tr.step("filter", "reject", f"{setup_key} {cand.side}: against {desk.market_index} "
                                                    f"({ctx.state})", symbol=name, setup=setup_key)
                        continue
                    if desk.relative_strength and not rs_allowed(stock_chg, ctx.day_change_pct, cand.side):
                        tr.step("filter", "reject", f"{setup_key} {cand.side}: relative strength "
                                                    f"{stock_chg:+.2f}% vs {desk.market_index} "
                                                    f"{ctx.day_change_pct:+.2f}%", symbol=name, setup=setup_key)
                        continue
                cand = dc_replace(cand, features={**cand.features, "index_state": ctx.state,
                                               "index_change_pct": round(ctx.day_change_pct, 2),
                                               "stock_change_pct": round(stock_chg, 2)})
            align = 50.0 if reverting else htf_alignment(htf_bars, cand.side)
            if not reverting and desk.htf_gate and align < 100:
                tr.step("filter", "reject", f"{setup_key} {cand.side}: {desk.htf_timeframe} trend does not agree",
                        symbol=name, setup=setup_key)
                continue
            if not reverting and desk.day_trend_filter and not day_trend_allowed(bars, cand.side):
                pc = prior_close(bars)
                tr.step("filter", "reject", f"{setup_key} {cand.side}: against the day (previous close "
                                            f"{_r(pc) if pc is not None else 'unknown'})", symbol=name, setup=setup_key)
                continue
            if desk.vol_band_filter:
                vp = vol_percentile(bars)
                if vp is not None and not 20 <= vp <= 80:
                    tr.step("filter", "reject", f"{setup_key}: volatility at the {vp:.0f}th percentile "
                                                "(trades only between 20 and 80)", symbol=name, setup=setup_key)
                    continue
                cand = dc_replace(cand, features={**cand.features, "vol_pctile": _r(vp) if vp is not None else None})
            fit = reversion_fit(reg.regime, cand.side) if reverting else regime_fit(reg.regime, cand.side)
            sc = score(snap.scoring, setup_quality=cand.quality, regime_fit=fit, htf_alignment=align)
            passed = sc.total >= snap.scoring.score_threshold
            tr.step("score", "pass" if passed else "fail",
                    f"score {sc.total:.1f} {'≥' if passed else '<'} {snap.scoring.score_threshold:g} "
                    f"(setup {sc.setup:.0f}, regime {sc.regime:.0f}, HTF {sc.htf:.0f})"
                    + (" → candidate" if passed else ""),
                    symbol=name, setup=setup_key, data=sc.as_dict())
            if not passed:
                continue
            regime = {"regime": reg.regime, "adx": _r(reg.adx), "ema20": _r(reg.ema_fast), "ema50": _r(reg.ema_slow)}
            recent = [
                {"t": ts.strftime("%H:%M"), "o": r.open, "h": r.high, "l": r.low, "c": r.close, "v": int(r.volume)}
                for ts, r in bars.tail(12).iterrows()
            ]
            out.append((cand, sc, {**regime, "recent_bars": recent}, align, tradable))
        return out

    # -------------------------------------------------------------- decide
    def _select_option(self, snap: Snapshot, desk_key: str, cand: Candidate, tradable: Tradable, now: datetime,
                       allow_agent: bool) -> "Selection":
        """Which option to buy for this signal: the Options Strategist's pick from the filtered chain, the rule's
        pick when the strategist is unavailable, or none (skip). Without live chains: the desk's fixed offset."""
        from orion.firm.option_chain import build_table, context_for, gather, roots_for, rule_pick, table_for_agent

        desk = snap.desks[desk_key]
        steps: list[ReviewStep] = []
        context = (context_for(self.chains, tradable.underlying, side=cand.side, entry=cand.entry, stop=cand.stop,
                               target=cand.target, now=now) if self.chains is not None else None)
        if self.chains is not None and desk.option_strategist:
            try:
                chains = gather(self.chains, desk, tradable.underlying, now.date())
            except Exception as e:  # chain unavailable: fall back to the fixed strike rather than miss the trade
                chains = None
                steps.append(ReviewStep(None, "strike_selection", "skipped", 1.0,
                                        f"Option chain unavailable ({str(e)[:120]}); used the fixed {desk.option_offset} strike"))
            if chains is not None:
                multipliers = {r: snap.contracts[r.upper()].multiplier for r in roots_for(desk, tradable.underlying)
                               if desk.exchange == "MCX" and r.upper() in snap.contracts}
                rows = build_table(chains=chains, multipliers=multipliers, side=cand.side, entry=cand.entry,
                                   stop=cand.stop, target=cand.target, desk=desk, risk=snap.risk,
                                   capital=snap.desk_capital(desk_key), today=now.date())
                if desk.exchange == "NFO" and is_stock(tradable.underlying):
                    atm = sorted((r for r in rows if r.moneyness == "ATM" and r.iv), key=lambda r: r.expiry)
                    why_not = iv_reason(desk, atm[0].iv if atm else None, cand.features.get("realised_vol_pct"))
                    if why_not:
                        steps.append(ReviewStep(None, "strike_selection", "reject", 0.0, f"Stock check: {why_not}"))
                        return Selection(None, None, steps, context)
                eligible = {r.symbol: r for r in rows if r.eligible}
                choice = None
                if allow_agent and self.reviewer is not None and eligible:
                    signal = {"underlying": tradable.underlying, "signal_side": cand.side,
                              "option_type": "CE" if cand.side == "BUY" else "PE", "setup": cand.setup,
                              "timeframe": desk.timeframe, "entry": cand.entry, "stop": cand.stop,
                              "target": cand.target, "time": now.strftime("%Y-%m-%d %H:%M IST"),
                              "session_close": snap.session(desk_key).close, "lots": desk.option_lots,
                              "prefer_mini": desk.option_prefer_mini}
                    if context and context.get("available"):
                        signal["chain_context"] = context
                    step, choice = self.reviewer.select_option(snap, signal, table_for_agent(rows), set(eligible), now)
                    if step is not None:
                        steps.append(step)
                    if choice is not None and choice.action == "skip":
                        return Selection(None, None, steps, context)
                if choice is not None:
                    row = eligible[choice.symbol]
                else:
                    row = rule_pick(rows, desk.option_prefer_mini)
                    why = ("entries are closed" if not allow_agent else
                           "no eligible contract" if not eligible else
                           "the strategist is unavailable" if not steps or steps[-1].outcome != "error" else
                           "the strategist's answer was unusable")
                    if row is None:
                        rejected = "; ".join(f"{r.root} {r.moneyness} {r.expiry:%d%b}: {r.reason}" for r in rows[:6])
                        steps.append(ReviewStep(None, "strike_selection", "reject", 0.0,
                                                "No option worth buying: " + (rejected or "no contracts in the chain")))
                        return Selection(None, None, steps, context)
                    steps.append(ReviewStep(None, "strike_selection", "deterministic", 1.0,
                                            f"Rule pick ({why}): {row.symbol} {row.moneyness}, delta {row.delta:.2f}, "
                                            f"decays {row.theta_pct_day}%/day, spread {row.spread_pct}%, "
                                            f"premium R/R {row.premium_reward_risk}"))
                oc = OptionContract(row.symbol, row.exchange, row.root, row.expiry, row.strike, row.option_type,
                                    row.multiplier, row.delta)
                return Selection(oc, row, steps, context)
        if self.option_picker is None:
            raise ValueError("options desk without an option picker")
        oc = self.option_picker.pick(tradable.underlying, cand.side, cand.entry, now, desk)
        if oc is None:
            raise ValueError(f"no {cand.side} option contract for {tradable.underlying} (expiry/strike unavailable)")
        if oc.exchange == "MCX":  # the broker reports MCX lots as 1: the contract spec has the real multiplier
            spec = snap.contracts.get(oc.underlying.upper())
            oc = dc_replace(oc, lot_size=spec.multiplier if spec else oc.lot_size)
        return Selection(oc, None, steps, context)

    def _option_trade(self, snap: Snapshot, desk_key: str, cand: Candidate, tradable: Tradable, now: datetime,
                      oc: OptionContract, row: ChainRow | None = None,
                      context: dict | None = None) -> tuple[Candidate, Tradable, float]:
        """Map a signal on the underlying to the chosen option: a call for long signals, a put for short ones.
        The underlying's stop and target become premium levels via delta, capped by the desk's premium stop."""
        from orion.firm.option_chain import row_features

        desk = snap.desks[desk_key]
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
                    "lot_size": oc.lot_size, "option_root": oc.underlying,
                    **({"chain": row_features(row)} if row is not None else {}),
                    **({"chain_context": context} if context else {})}
        option_cand = dc_replace(cand, symbol=oc.symbol, exchange=oc.exchange, side="BUY", entry=round(px, 2),
                                 stop=round(premium_stop, 2), target=round(premium_target, 2), features=features)
        option_tradable = Tradable(tradable.underlying, oc.symbol, oc.exchange, "options", oc.lot_size,
                                   option_group(tradable.underlying), oc.expiry)
        return option_cand, option_tradable, round(px, 2)

    def _record_option_skip(self, snap: Snapshot, desk_key: str, cand: Candidate, sc, regime: dict, htf: float,
                            tradable: Tradable, now: datetime, scan_id: str, steps: list[ReviewStep],
                            context: dict | None = None) -> str | None:
        """No option worth buying: a vetoed decision on the underlying, with the strategist's (or rule's) reasons."""
        desk = snap.desks[desk_key]
        regime = {k: v for k, v in regime.items() if k != "recent_bars"}
        rec = {
            "session_date": now.date(), "desk_key": desk_key, "scan_run_id": scan_id, "symbol": tradable.symbol,
            "exchange": tradable.exchange, "side": cand.side, "setup": cand.setup, "bar_ts": cand.bar_ts,
            "score": sc.total, "score_parts": sc.as_dict(),
            "features": {**cand.features, "regime": regime, "htf_alignment": htf, "index": tradable.underlying,
                         "index_side": cand.side, "index_entry": cand.entry, "index_stop": cand.stop,
                         "index_target": cand.target, **({"chain_context": context} if context else {})},
            "entry": cand.entry, "stop": cand.stop, "target": cand.target, "proposed_qty": 0,
            "status": "reviewing", "config_versions": snap.versions_for(desk_key, [k for k in (desk.analyst_agent,) if k]),
            "instrument": "options", "underlying": tradable.underlying, "multiplier": tradable.multiplier,
        }
        decision_id = self.ledger.insert_decision(rec)
        if decision_id is None:
            return None
        self._link_runs(steps, decision_id)
        agents = any(s.agent_key for s in steps)
        self.ledger.update_decision(decision_id, status="vetoed", final_qty=0, review={
            "approved": False, "mode": "agents" if agents else "deterministic", "multiplier": 0.0,
            "steps": [s.__dict__ for s in steps]})
        return decision_id

    def _link_runs(self, steps: list[ReviewStep], decision_id: str) -> None:
        for st in steps:
            if st.run_id and hasattr(self.ledger, "link_agent_run"):
                self.ledger.link_agent_run(st.run_id, decision_id)

    def _decide(self, snap: Snapshot, desk_key: str, cand: Candidate, sc, regime: dict, htf: float,
                tradable: Tradable, now: datetime, scan_id: str, trace: ScanTrace | None = None) -> str | None:
        name = tradable.underlying

        def settle(decision_id: str, **fields: Any) -> str:
            """Write the decision's final state, and note the outcome in the scan trace."""
            fill_px = fields.pop("_fill", None)
            self.ledger.update_decision(decision_id, **fields)
            if fill_px is not None:
                fields["_fill"] = fill_px
            if trace is not None:
                trace.step("decision", fields.get("status", "?"), _decision_line(fields, cand.symbol),
                           symbol=name, setup=cand.setup, decision_id=decision_id)
            return decision_id

        fill_override: float | None = None
        pre_steps: list[ReviewStep] = []
        if tradable.instrument == "options":
            if self.ledger.option_signal_seen(desk_key, tradable.underlying, cand.setup, cand.side, now.date()):
                if trace is not None:
                    trace.step("decision", "skip", f"{cand.setup} {cand.side} already acted on today",
                               symbol=name, setup=cand.setup)
                return None  # already bought or skipped on this setup and direction today
            closed = entries_closed(snap, desk_key, now, self.ledger.day_halt(now.date()))
            sel = self._select_option(snap, desk_key, cand, tradable, now, allow_agent=not closed)
            pre_steps = sel.steps
            if sel.contract is None:
                did = self._record_option_skip(snap, desk_key, cand, sc, regime, htf, tradable, now, scan_id,
                                               pre_steps, sel.context)
                if trace is not None and did:
                    trace.step("decision", "vetoed", _decision_line({"status": "vetoed", "review": {
                        "steps": [st.__dict__ for st in pre_steps]}}, cand.symbol),
                        symbol=name, setup=cand.setup, decision_id=did)
                return did
            cand, tradable, fill_override = self._option_trade(snap, desk_key, cand, tradable, now, sel.contract,
                                                               sel.row, sel.context)
        capital = snap.desk_capital(desk_key)
        desk = snap.desks[desk_key]
        if tradable.instrument == "options":
            qty = desk.option_lots  # one lot (or the desk's setting); the risk gate still caps the premium
        else:
            qty = size(snap.risk, capital, cand.entry, cand.stop, multiplier=tradable.multiplier,
                       instrument=tradable.instrument)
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
            if trace is not None:
                trace.step("decision", "skip", f"{cand.setup} {cand.side} on {cand.symbol} already fired today",
                           symbol=name, setup=cand.setup)
            return None  # this setup already fired for this contract today
        self._link_runs(pre_steps, decision_id)
        if qty < 1:  # recorded (not dropped) so the desk's signals stay visible
            reason = too_small_reason(snap.risk, capital, cand.entry, cand.stop, tradable.multiplier,
                                      tradable.instrument)
            return settle(
                decision_id, status="blocked", final_qty=0,
                review={"approved": False, "mode": "deterministic", "multiplier": 0.0, "steps": [
                    *[st.__dict__ for st in pre_steps], {
                    "agent_key": None, "purpose": "sizing", "outcome": "reject", "multiplier": 0.0,
                    "note": f"Agents not consulted: {reason}", "run_id": None}]},
                gate={"action": "block", "qty": 0, "reasons": [reason], "checks": {"position_size": False}})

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
        review["steps"][0:0] = [st.__dict__ for st in pre_steps]  # strike selection comes first
        if not outcome.approved:
            return settle(decision_id, status="vetoed", review=review, final_qty=0)
        reviewed_qty = math.floor(qty * outcome.multiplier)
        if reviewed_qty < 1:  # e.g. "reduce ×0.5" on a single lot: the agents' reduction removed the trade
            review["steps"].append({"agent_key": None, "purpose": "sizing", "outcome": "reject", "multiplier": 0.0,
                                    "note": f"Reduced {qty} × {outcome.multiplier:g} rounds to zero "
                                            f"{'lots' if tradable.instrument == 'futures' else 'shares'}",
                                    "run_id": None})
            return settle(decision_id, status="vetoed", review=review, final_qty=0)

        # 2. deterministic risk gate (final)
        book = self.ledger.book_state(now.date(), capital, desk_key, groups)
        trade = ProposedTrade(cand.symbol, cand.side, reviewed_qty, cand.entry, cand.stop, tradable.multiplier,
                              tradable.instrument, tradable.group)
        gate = evaluate(trade, book, snap.risk, snap.firm, snap.session(desk_key), now,
                        halt_reason=self.ledger.day_halt(now.date()),
                        one_lot_max_risk_pct=snap.desks[desk_key].one_lot_max_risk_pct)
        gate_d = gate.as_dict()
        if gate.action != "allow" and self.reviewer is not None:
            note = self.reviewer.explain_gate(snap, ctx, decision_id, gate_d)
            if note:
                review["steps"].append(note.__dict__)
        if gate.action == "block":
            return settle(decision_id, status="blocked", review=review, gate=gate_d, final_qty=0)

        # 3. paper fill
        if fill_override is not None:
            fill = fill_override  # options: priced (ask, or open + half-spread) when the contract was picked
        else:
            px = self.market.fill_price(cand.symbol, cand.exchange, now, side=cand.side)
            if px is None:
                return settle(decision_id, status="error", review=review, gate=gate_d, final_qty=0)
            slip = px * snap.paper.slippage_bps / 10_000
            fill = round(px + slip if cand.side == "BUY" else px - slip, 2)
        position_id = str(uuid.uuid4())
        self.ledger.open_position(PositionRow(
            id=position_id, desk_key=desk_key, decision_id=decision_id, symbol=cand.symbol,
            exchange=cand.exchange, side=cand.side, qty=gate.qty, entry_price=fill, stop=cand.stop,
            target=cand.target, opened_at=now, last_price=fill, instrument=tradable.instrument,
            underlying=tradable.underlying, multiplier=tradable.multiplier,
        ))
        settle(decision_id, status="filled", review=review, gate=gate_d, final_qty=gate.qty,
               position_id=position_id, _fill=fill)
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
            if mark is None and (not square_off or p.last_price is None):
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
                             multiplier=p.multiplier, instrument=p.instrument,
                             exchange=p.exchange).total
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
                             multiplier=p.multiplier, instrument=p.instrument,
                             exchange=p.exchange).total
        self.ledger.close_position(p.id, closed_at=now, exit_price=exit_px, exit_reason=reason, gross_pnl=gross,
                                   charges=charges, net_pnl=round(gross - charges, 2), last_price=exit_px)
        desk = snap.desks.get(p.desk_key)
        self._emit({"event": "exit", "desk_key": p.desk_key, "desk": desk.name if desk else p.desk_key,
                    "symbol": p.symbol, "side": p.side, "qty": p.qty, "instrument": p.instrument,
                    "price": exit_px, "entry": p.entry_price, "reason": reason,
                    "net_pnl": round(gross - charges, 2), "decision_id": p.decision_id})


_AGENT_NAMES = {"strike_selection": "strategist", "review": "analyst", "escalation": "CIO", "sizing": "sizing",
                "precheck": "precheck", "deterministic": "rule"}


def _decision_line(fields: dict, symbol: str) -> str:
    """How a decision ended, in one line: the step that settled it, and why."""
    status = fields.get("status", "?")
    steps = (fields.get("review") or {}).get("steps") or []
    gate = fields.get("gate") or {}
    if status == "filled":
        return f"filled {fields.get('final_qty')} {symbol} @ {fields.get('_fill', '?')}"
    if status == "blocked":
        reasons = gate.get("reasons") or []
        return "blocked by the risk gate: " + (reasons[0] if reasons else "no reason given")
    if status == "error":
        return "error: no fill price"
    deciding = next((st for st in reversed(steps)
                     if st.get("outcome") in ("reject", "reduce", "error", "skip")), steps[-1] if steps else None)
    if deciding is None:
        return status
    who = _AGENT_NAMES.get(deciding.get("purpose"), deciding.get("purpose") or "review")
    note = (deciding.get("note") or "").split("\n")[0][:220]
    return f"{status} by {who} ({deciding.get('outcome')}): {note}" if note else f"{status} by {who}"


def _r(x: float) -> float | None:
    return None if x != x else round(x, 2)  # NaN -> None
