"""Candidate score (0-100) and position size. Pure functions of config + inputs."""

from __future__ import annotations

import math
from dataclasses import dataclass

from orion.config.schema import RiskConfig, ScoringConfig


@dataclass(frozen=True)
class Score:
    total: float
    setup: float
    regime: float
    htf: float

    def as_dict(self) -> dict[str, float]:
        return {"total": self.total, "setup": self.setup, "regime": self.regime, "htf": self.htf}


def score(cfg: ScoringConfig, *, setup_quality: float, regime_fit: float, htf_alignment: float) -> Score:
    total = cfg.weight_setup * setup_quality + cfg.weight_regime * regime_fit + cfg.weight_htf * htf_alignment
    return Score(round(total, 2), setup_quality, regime_fit, htf_alignment)


def size(risk: RiskConfig, capital: float, entry: float, stop: float, *, multiplier: float = 1.0,
         instrument: str = "equity") -> int:
    """Shares (equity) or lots (futures) such that hitting the stop loses at most risk_per_trade_pct of
    capital, capped by the notional and lot limits. The risk gate re-checks all of this."""
    per_unit = abs(entry - stop) * multiplier
    unit_notional = entry * multiplier
    if per_unit <= 0 or unit_notional <= 0:
        return 0
    by_risk = math.floor(capital * risk.risk_per_trade_pct / 100 / per_unit)
    if instrument == "futures":
        by_notional = math.floor(capital * risk.futures_max_notional_pct / 100 / unit_notional)
        return max(0, min(by_risk, by_notional, risk.futures_max_lots))
    if instrument == "options":  # unit_notional = premium per lot
        by_premium = math.floor(capital * risk.options_max_premium_pct / 100 / unit_notional)
        return max(0, min(by_risk, by_premium, risk.options_max_lots))
    by_notional = math.floor(capital * risk.max_symbol_exposure_pct / 100 / unit_notional)
    return max(0, min(by_risk, by_notional))


def too_small_reason(risk: RiskConfig, capital: float, entry: float, stop: float, multiplier: float = 1.0,
                     instrument: str = "equity") -> str:
    """Why `size` returned 0, in words (for the decision record)."""
    unit = "lot" if instrument in ("futures", "options") else "share"
    per_unit = abs(entry - stop) * multiplier
    budget = capital * risk.risk_per_trade_pct / 100
    if per_unit > budget:
        return (f"Too small: 1 {unit} risks ₹{per_unit:,.0f} to the stop, above the ₹{budget:,.0f} risk budget "
                f"({risk.risk_per_trade_pct:g}% of ₹{capital:,.0f} desk capital)")
    notional = entry * multiplier
    cap_pct = {"futures": risk.futures_max_notional_pct, "options": risk.options_max_premium_pct}.get(
        instrument, risk.max_symbol_exposure_pct)
    return (f"Too small: 1 {unit} is ₹{notional:,.0f} notional, above the {cap_pct:g}% of desk capital "
            f"(₹{capital * cap_pct / 100:,.0f}) allowed")
