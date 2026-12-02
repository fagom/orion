"""Option chain analysis for buying one option on a signal: per-strike metrics, hard filters, and a rule-based pick.

The table this builds is what the Options Strategist agent reads (and chooses from); `rule_pick` is the
deterministic fallback when the agent is off, out of budget, or fails. Nothing here calls an LLM.

Metrics per strike (premium in the option's own points, money per lot = points x multiplier):
  * spread % = (ask - bid) / ltp, theta % per day = |theta| / ltp
  * gain at target = |delta| x move + 1/2 gamma x move^2 (move = |target - entry| of the signal, underlying points)
  * decay = |theta| x HOLD_DAYS (an intraday hold is at most a session)
  * risk = min(|delta| x adverse move, premium x premium-stop cap) + decay
  * reward/risk = (gain - decay) / risk; expected premium at target = ltp + gain - decay
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Any, Protocol

from orion.config.schema import DeskConfig, RiskConfig
from orion.data.openalgo_client import OpenAlgoReadClient
from orion.data.recorder import MCX_MINIS, UNDERLYINGS, compact_expiry, expiry_date
from orion.firm.instruments import option_type_for, pick_expiry

HOLD_DAYS = 0.5          # decay charged to an intraday hold
ITM_STEPS, OTM_STEPS = 2, 3  # strikes considered either side of ATM


@dataclass
class ChainRow:
    symbol: str
    root: str            # CRUDEOIL, CRUDEOILM, NIFTY, ...
    exchange: str
    expiry: date
    days_to_expiry: int
    strike: float
    option_type: str     # CE | PE
    moneyness: str       # ITM2 | ITM1 | ATM | OTM1 | ...
    mini: bool
    ltp: float
    bid: float
    ask: float
    spread_pct: float | None
    volume: int
    oi: int
    iv: float | None
    delta: float         # absolute
    gamma: float
    theta: float         # premium points per day (negative for a bought option)
    vega: float
    theta_pct_day: float | None
    multiplier: float    # money per premium point per lot
    premium_per_lot: float
    expected_premium_at_target: float
    premium_reward_risk: float
    eligible: bool = True
    reason: str | None = None

    def brief(self) -> dict[str, Any]:
        """What the agent sees for one row."""
        d = {
            "symbol": self.symbol, "contract": f"{self.root}{' (mini)' if self.mini else ''}",
            "expiry": self.expiry.isoformat(), "days_to_expiry": self.days_to_expiry, "strike": self.strike,
            "type": self.option_type, "moneyness": self.moneyness, "premium": self.ltp,
            "cost_per_lot_inr": round(self.premium_per_lot), "bid": self.bid, "ask": self.ask,
            "spread_pct": self.spread_pct, "volume": self.volume, "oi": self.oi, "iv": self.iv,
            "delta": round(self.delta, 3), "gamma": self.gamma, "theta_per_day": self.theta,
            "theta_pct_of_premium_per_day": self.theta_pct_day, "vega": self.vega,
            "expected_premium_if_target_hit": self.expected_premium_at_target,
            "premium_reward_to_risk": self.premium_reward_risk,
        }
        if not self.eligible:
            d["rejected_because"] = self.reason
        return d


class ChainSource(Protocol):
    def expiries(self, root: str, today: date) -> list[date]: ...
    def chain(self, root: str, expiry: date, strikes_each_side: int) -> dict: ...


class LiveChainSource:
    """OpenAlgo option chains with Greeks. Expiries are cached per day. With a database engine, `history` reads
    the recorder's chain snapshots (for PCR/OI change today and IV rank)."""

    def __init__(self, client: OpenAlgoReadClient, engine=None):
        self.client = client
        self.engine = engine
        self._expiries: dict[tuple[str, date], list[date]] = {}

    def history(self, root: str, now: datetime, days: int = 10) -> list[dict]:
        if self.engine is None:
            return []
        from sqlalchemy import text

        with self.engine.connect() as c:
            rows = c.execute(text(
                "select taken_at, atm_strike, chain from chain_snapshots where underlying = :u "
                "and taken_at >= :since and taken_at <= :now order by taken_at limit 600"),
                {"u": root.upper(), "since": now - timedelta(days=days), "now": now}).mappings().all()
        return [{"taken_at": r["taken_at"].astimezone(now.tzinfo) if now.tzinfo else r["taken_at"],
                 "atm_strike": float(r["atm_strike"]) if r["atm_strike"] is not None else None,
                 "chain": r["chain"]} for r in rows]

    def expiries(self, root, today):
        key = (root, today)
        if key not in self._expiries:
            _, opt_exchange = UNDERLYINGS.get(root.upper(), ("NSE_INDEX", "NFO"))
            rows = self.client.call("expiry", {"symbol": root, "exchange": opt_exchange,
                                               "instrumenttype": "options"}) or []
            self._expiries[key] = sorted(expiry_date(r) for r in rows)
        return self._expiries[key]

    def chain(self, root, expiry, strikes_each_side):
        idx_exchange, _ = UNDERLYINGS.get(root.upper(), ("NSE_INDEX", "NFO"))
        data = self.client.call("optionchain", {
            "underlying": root, "exchange": idx_exchange,
            "expiry_date": compact_expiry(expiry.strftime("%d-%b-%y").upper()),
            "strike_count": strikes_each_side, "with_greeks": True,
        })
        return data if isinstance(data, dict) else {"chain": data or []}


def roots_for(desk: DeskConfig, underlying: str) -> list[str]:
    """The option roots to consider for a signal: the underlying, plus its MCX mini when the desk allows it."""
    roots = [underlying.upper()]
    if desk.exchange == "MCX" and desk.option_include_minis and underlying.upper() in MCX_MINIS:
        roots.append(MCX_MINIS[underlying.upper()])
    return roots


def _f(x: Any, default: float = 0.0) -> float:
    try:
        return float(x) if x is not None else default
    except (TypeError, ValueError):
        return default


def moneyness(strike: float, atm: float, step: float, option_type: str) -> tuple[str, int]:
    """Label and signed steps (negative = in the money)."""
    n = round((strike - atm) / step) if step else 0
    steps = n if option_type == "CE" else -n
    if steps == 0:
        return "ATM", 0
    return (f"ITM{-steps}" if steps < 0 else f"OTM{steps}"), steps


def build_table(*, chains: list[tuple[str, date, dict]], multipliers: dict[str, float], side: str, entry: float,
                stop: float, target: float, desk: DeskConfig, risk: RiskConfig, capital: float,
                today: date) -> list[ChainRow]:
    """Rows near the money of the option type that profits from the signal, with metrics and filter verdicts."""
    otype = option_type_for(side)
    move, adverse = abs(target - entry), abs(entry - stop)
    budget = capital * risk.options_max_premium_pct / 100
    rows: list[ChainRow] = []
    for root, expiry, payload in chains:
        strikes = sorted(_f(r.get("strike")) for r in payload.get("chain", []) if r.get("strike") is not None)
        if not strikes:
            continue
        step = min((b - a for a, b in zip(strikes, strikes[1:]) if b > a), default=0) or 1
        atm = _f(payload.get("atm_strike")) or min(strikes, key=lambda k: abs(k - _f(payload.get("underlying_ltp"))))
        for r in payload.get("chain", []):
            leg = r.get(otype.lower()) or {}
            strike = _f(r.get("strike"))
            label, steps = moneyness(strike, atm, step, otype)
            if not leg.get("symbol") or steps < -ITM_STEPS or steps > OTM_STEPS:
                continue
            ltp, bid, ask = _f(leg.get("ltp")), _f(leg.get("bid")), _f(leg.get("ask"))
            delta, gamma, theta = abs(_f(leg.get("delta"))), _f(leg.get("gamma")), _f(leg.get("theta"))
            mult = multipliers.get(root) or _f(leg.get("lotsize"), 1.0) or 1.0
            px = ask if ask > 0 else ltp
            gain = delta * move + 0.5 * gamma * move * move
            decay = abs(theta) * HOLD_DAYS
            risk_pts = min(delta * adverse, px * desk.option_max_premium_loss_pct / 100) + decay
            row = ChainRow(
                symbol=leg["symbol"], root=root, exchange=UNDERLYINGS.get(root, ("", "NFO"))[1], expiry=expiry,
                days_to_expiry=(expiry - today).days, strike=strike, option_type=otype, moneyness=label,
                mini=root in MCX_MINIS.values(), ltp=ltp, bid=bid, ask=ask,
                spread_pct=round((ask - bid) / ltp * 100, 2) if ltp > 0 and ask > 0 and bid > 0 else None,
                volume=int(_f(leg.get("volume"))), oi=int(_f(leg.get("oi"))),
                iv=_f(leg.get("implied_volatility"), None) if leg.get("implied_volatility") is not None else None,
                delta=delta, gamma=gamma, theta=theta, vega=_f(leg.get("vega")),
                theta_pct_day=round(abs(theta) / ltp * 100, 2) if ltp > 0 else None, multiplier=mult,
                premium_per_lot=round(px * mult, 2), expected_premium_at_target=round(ltp + gain - decay, 2),
                premium_reward_risk=round((gain - decay) / risk_pts, 2) if risk_pts > 0 else 0.0,
            )
            row.eligible, row.reason = _check(row, desk, budget)
            rows.append(row)
    rows.sort(key=lambda r: (r.expiry, r.root, r.strike))
    return rows


def _check(r: ChainRow, desk: DeskConfig, budget: float) -> tuple[bool, str | None]:
    if r.ltp <= 0 or r.delta <= 0:
        return False, "no price or Greeks"
    if r.spread_pct is None or r.spread_pct > desk.option_max_spread_pct:
        return False, f"spread {r.spread_pct}% > {desk.option_max_spread_pct}%" if r.spread_pct is not None \
            else "no bid/ask"
    if r.volume < desk.option_min_volume:
        return False, f"volume {r.volume} < {desk.option_min_volume}"
    if r.oi < desk.option_min_oi:
        return False, f"open interest {r.oi} < {desk.option_min_oi}"
    if r.theta_pct_day is not None and r.theta_pct_day > desk.option_max_theta_pct_day:
        return False, f"decays {r.theta_pct_day}%/day > {desk.option_max_theta_pct_day}%"
    cost = r.premium_per_lot * desk.option_lots
    if cost > budget:
        return False, f"{desk.option_lots} lot costs ₹{cost:,.0f} > premium cap ₹{budget:,.0f}"
    if r.premium_reward_risk <= 0:
        return False, "decay exceeds the expected gain"
    return True, None


def rule_pick(rows: list[ChainRow], prefer_mini: bool) -> ChainRow | None:
    """Best eligible row by premium reward/risk, with a small decay penalty; the mini wins when preferred."""
    ok = [r for r in rows if r.eligible]
    if prefer_mini and any(r.mini for r in ok):
        ok = [r for r in ok if r.mini]
    if not ok:
        return None
    return max(ok, key=lambda r: r.premium_reward_risk - 0.05 * (r.theta_pct_day or 0))


def gather(source: ChainSource, desk: DeskConfig, underlying: str, today: date,
           strikes_each_side: int = 6) -> list[tuple[str, date, dict]]:
    """The nearest allowed expiry and the next, for each root (the underlying and, on MCX, its mini)."""
    out = []
    for root in roots_for(desk, underlying):
        exps = source.expiries(root, today)
        first = pick_expiry(exps, today, desk.option_min_days_to_expiry)
        if first is None:
            continue
        later = [e for e in sorted(exps) if e > first][:1]
        for exp in [first, *later]:
            out.append((root, exp, source.chain(root, exp, strikes_each_side)))
    return out


def context_for(source: ChainSource, underlying: str, *, side: str, entry: float, stop: float, target: float,
                now: datetime, strikes_each_side: int = 15) -> dict[str, Any]:
    """Chain-level context (OI walls, PCR, max pain, IV) from the nearest expiry, where most open interest sits."""
    from orion.firm.chain_context import chain_context

    root = underlying.upper()
    try:
        exp = next((e for e in sorted(source.expiries(root, now.date())) if e >= now.date()), None)
        if exp is None:
            return {"available": False, "reason": "no expiry"}
        payload = source.chain(root, exp, strikes_each_side)
        hist = source.history(root, now) if hasattr(source, "history") else []
        return chain_context(payload, side=side, entry=entry, stop=stop, target=target, expiry=exp,
                             today=now.date(), history=hist)
    except Exception as e:  # context is advisory: never block a trade on it
        return {"available": False, "reason": str(e)[:160]}


def table_for_agent(rows: list[ChainRow], limit_rejected: int = 8) -> str:
    eligible = [r.brief() for r in rows if r.eligible]
    rejected = [r.brief() for r in rows if not r.eligible][:limit_rejected]
    return json.dumps({"eligible": eligible, "rejected": rejected}, default=str, indent=1)


def row_features(r: ChainRow) -> dict[str, Any]:
    """Stored on the decision (and shown to the desk analyst)."""
    keep = ("moneyness", "spread_pct", "volume", "oi", "iv", "gamma", "theta", "vega", "theta_pct_day",
            "premium_per_lot", "expected_premium_at_target", "premium_reward_risk", "mini")
    d = asdict(r)
    return {k: d[k] for k in keep}
