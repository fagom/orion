"""Chain-level context for an options signal: what the whole option chain says about the trade, as facts for
the Options Strategist and the desk analyst. Deterministic; nothing here decides or calls an LLM.

From the live chain of the nearest expiry (where most open interest sits):
  * PCR (put/call open interest) over the strikes read
  * OI walls: the strikes with the most call OI (resistance) and put OI (support), and the nearest heavy wall
    in the trade's direction and behind it, in R from the entry (1R = entry to stop)
  * whether the signal's target lies beyond that wall
  * max pain (the strike where option buyers collectively lose the most at expiry)
  * ATM IV and skew (OTM put IV minus OTM call IV, 2 strikes out)
From the recorded snapshots (chain_snapshots), when there are enough:
  * PCR and ATM-strike call/put OI change since the first snapshot today
  * ATM IV rank against the last 10 days

Every decision stores this context, so later studies can test whether any of it predicts outcomes before it is
allowed to filter trades.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

WALL_SHARE = 0.6        # a strike is a "heavy" wall when its OI is at least this share of the side's maximum
MIN_IV_HISTORY = 20     # snapshots needed before reporting an IV rank ...
MIN_IV_DAYS = 5         # ... spread over at least this many days


def _f(x: Any) -> float:
    try:
        return float(x) if x is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


@dataclass
class _Row:
    strike: float
    ce_oi: float
    pe_oi: float
    ce_iv: float | None
    pe_iv: float | None


def _rows(payload: dict) -> list[_Row]:
    out = []
    for r in payload.get("chain") or []:
        if r.get("strike") is None:
            continue
        ce, pe = r.get("ce") or {}, r.get("pe") or {}
        out.append(_Row(_f(r["strike"]), _f(ce.get("oi")), _f(pe.get("oi")),
                        _f(ce.get("implied_volatility")) or None, _f(pe.get("implied_volatility")) or None))
    return sorted(out, key=lambda r: r.strike)


def atm_of(payload: dict, rows: list[_Row]) -> float | None:
    atm = _f(payload.get("atm_strike"))
    if atm:
        return atm
    spot = _f(payload.get("underlying_ltp"))
    return min(rows, key=lambda r: abs(r.strike - spot)).strike if rows and spot else None


def pcr(rows: list[_Row]) -> float | None:
    ce = sum(r.ce_oi for r in rows)
    return round(sum(r.pe_oi for r in rows) / ce, 2) if ce else None


def atm_iv(payload: dict) -> float | None:
    rows = _rows(payload)
    atm = atm_of(payload, rows)
    row = next((r for r in rows if r.strike == atm), None)
    if row is None:
        return None
    ivs = [v for v in (row.ce_iv, row.pe_iv) if v]
    return round(sum(ivs) / len(ivs), 2) if ivs else None


def max_pain(rows: list[_Row]) -> float | None:
    """Expiry price (among the strikes) that minimises what option holders are paid in total."""
    if not rows:
        return None

    def payout(s: float) -> float:
        return sum(r.ce_oi * max(0.0, s - r.strike) + r.pe_oi * max(0.0, r.strike - s) for r in rows)
    return min((r.strike for r in rows), key=payout)


def chain_context(payload: dict, *, side: str, entry: float, stop: float, target: float, expiry: date,
                  today: date, history: list[dict] | None = None) -> dict[str, Any]:
    rows = _rows(payload)
    if not rows:
        return {"available": False, "reason": "empty chain"}
    long = side == "BUY"
    spot = _f(payload.get("underlying_ltp")) or entry
    risk = abs(entry - stop) or 1.0
    atm = atm_of(payload, rows)
    max_ce, max_pe = max(r.ce_oi for r in rows), max(r.pe_oi for r in rows)
    call_wall = max(rows, key=lambda r: r.ce_oi).strike if max_ce else None
    put_wall = max(rows, key=lambda r: r.pe_oi).strike if max_pe else None
    heavy_calls = [r.strike for r in rows if max_ce and r.ce_oi >= WALL_SHARE * max_ce]
    heavy_puts = [r.strike for r in rows if max_pe and r.pe_oi >= WALL_SHARE * max_pe]

    # Long: resistance = heavy call strikes above the entry, support = heavy put strikes below. Short: mirrored.
    if long:
        ahead = min((k for k in heavy_calls if k > entry), default=None)
        behind = max((k for k in heavy_puts if k < entry), default=None)
    else:
        ahead = max((k for k in heavy_puts if k < entry), default=None)
        behind = min((k for k in heavy_calls if k > entry), default=None)
    ahead_r = round(abs(ahead - entry) / risk, 2) if ahead is not None else None
    behind_r = round(abs(entry - behind) / risk, 2) if behind is not None else None
    target_r = round(abs(target - entry) / risk, 2)
    beyond = (target > ahead if long else target < ahead) if ahead is not None else False

    step = min((b.strike - a.strike for a, b in zip(rows, rows[1:]) if b.strike > a.strike), default=0) or 1
    put_otm = next((r for r in rows if atm is not None and abs(r.strike - (atm - 2 * step)) < step / 2), None)
    call_otm = next((r for r in rows if atm is not None and abs(r.strike - (atm + 2 * step)) < step / 2), None)
    skew = (round(put_otm.pe_iv - call_otm.ce_iv, 2)
            if put_otm and call_otm and put_otm.pe_iv and call_otm.ce_iv else None)
    iv_now = atm_iv(payload)
    mp = max_pain(rows)

    ctx: dict[str, Any] = {
        "available": True, "expiry": expiry.isoformat(), "days_to_expiry": (expiry - today).days,
        "spot": round(spot, 2), "atm_strike": atm, "strikes_read": len(rows),
        "pcr_oi": pcr(rows),
        "call_wall": call_wall, "put_wall": put_wall,
        "wall_ahead": ahead, "wall_ahead_r": ahead_r,
        "wall_behind": behind, "wall_behind_r": behind_r,
        "target_r": target_r, "target_beyond_wall": beyond,
        "max_pain": mp, "max_pain_vs_spot_pct": round((mp - spot) / spot * 100, 2) if mp and spot else None,
        "atm_iv": iv_now, "iv_skew_put_minus_call": skew,
    }
    ctx.update(_history_facts(history or [], rows, atm, iv_now, today))
    ctx["notes"] = _notes(ctx, long)
    return ctx


def _history_facts(history: list[dict], rows: list[_Row], atm: float | None, iv_now: float | None,
                   today: date) -> dict[str, Any]:
    """`history`: recorded snapshots, oldest first, each {"taken_at": datetime, "chain": [...], "atm_strike": ...}."""
    out: dict[str, Any] = {"pcr_change_today": None, "atm_ce_oi_change_today": None,
                           "atm_pe_oi_change_today": None, "iv_rank_10d": None}
    todays = [h for h in history if _day(h["taken_at"]) == today]
    if todays:
        first = _rows({"chain": todays[0]["chain"]})
        p0, p1 = pcr(first), pcr(rows)
        if p0 is not None and p1 is not None:
            out["pcr_change_today"] = round(p1 - p0, 2)
        then = next((r for r in first if r.strike == atm), None)
        now = next((r for r in rows if r.strike == atm), None)
        if then and now:
            out["atm_ce_oi_change_today"] = round(now.ce_oi - then.ce_oi)
            out["atm_pe_oi_change_today"] = round(now.pe_oi - then.pe_oi)
    ivs = [v for v in (atm_iv({"chain": h["chain"], "atm_strike": h.get("atm_strike")}) for h in history) if v]
    days = {_day(h["taken_at"]) for h in history}
    if iv_now is not None and len(ivs) >= MIN_IV_HISTORY and len(days) >= MIN_IV_DAYS:
        out["iv_rank_10d"] = round(100 * sum(v <= iv_now for v in ivs) / len(ivs))
    return out


def _day(ts: Any) -> date | None:
    return ts.date() if isinstance(ts, datetime) else None


def _notes(c: dict, long: bool) -> list[str]:
    n = []
    side = "call" if long else "put"
    if c["wall_ahead"] is not None:
        n.append(f"Heavy {side} OI at {c['wall_ahead']:g}, {c['wall_ahead_r']}R ahead of the entry"
                 + (f"; the target ({c['target_r']}R) lies beyond it" if c["target_beyond_wall"] else ""))
    else:
        n.append(f"No heavy {side} OI wall ahead within the strikes read")
    if c["wall_behind"] is not None:
        n.append(f"Heavy {'put' if long else 'call'} OI support at {c['wall_behind']:g}, {c['wall_behind_r']}R behind")
    if c["pcr_oi"] is not None:
        trend = f", {c['pcr_change_today']:+.2f} since the first snapshot today" if c["pcr_change_today"] is not None else ""
        n.append(f"PCR {c['pcr_oi']}{trend}")
    if c["iv_rank_10d"] is not None:
        n.append(f"ATM IV {c['atm_iv']} is at the {c['iv_rank_10d']}th percentile of the last 10 days")
    if c["max_pain"] is not None and c["days_to_expiry"] <= 2:
        n.append(f"Expiry in {c['days_to_expiry']}d; max pain {c['max_pain']:g} ({c['max_pain_vs_spot_pct']:+}% from spot)")
    return n
