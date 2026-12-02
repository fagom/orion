"""Does the option chain's context predict how options trades turn out?

Every options decision stores `features.chain_context` (OI walls, PCR, IV rank, ...; see orion/firm/chain_context.py).
This groups the closed paper trades by each context feature and prints trades, win rate, net per trade and total, so
a filter (for example "skip when the target lies beyond the call wall") is only switched on once it shows up here,
with enough trades and in both halves of the period.

    uv run python -m orion.backtest.chain_study --from 2026-12-02
    uv run python -m orion.backtest.chain_study --desk index-options --mode live
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

from sqlalchemy import text


@dataclass
class Trade:
    day: date
    desk: str
    side: str        # the signal's direction on the underlying
    net: float
    ctx: dict[str, Any]


def _bucket_r(v: float | None) -> str:
    if v is None:
        return "none in range"
    return "<1R" if v < 1 else "1-2R" if v < 2 else ">=2R"


def _pcr_with_trade(t: Trade) -> str:
    ch = t.ctx.get("pcr_change_today")
    if ch is None:
        return "unknown"
    if abs(ch) < 0.05:
        return "flat"
    rising = ch > 0
    return "with the trade" if rising == (t.side == "BUY") else "against the trade"


def _iv(t: Trade) -> str:
    r = t.ctx.get("iv_rank_10d")
    return "unknown" if r is None else "low (<33)" if r < 33 else "mid" if r < 67 else "high (>=67)"


#: Feature -> how to bucket a trade.
FEATURES: dict[str, Callable[[Trade], str]] = {
    "target beyond the wall ahead": lambda t: str(bool(t.ctx.get("target_beyond_wall"))),
    "wall ahead, distance": lambda t: _bucket_r(t.ctx.get("wall_ahead_r")),
    "support behind, distance": lambda t: _bucket_r(t.ctx.get("wall_behind_r")),
    "PCR change today": _pcr_with_trade,
    "ATM IV rank (10 days)": _iv,
}


def load(engine, *, start: date | None, end: date | None, desk: str | None, mode: str) -> list[Trade]:
    q = """
        select p.closed_at, p.desk_key, p.net_pnl, d.features
        from positions p join decisions d on d.id = p.decision_id
        where p.closed_at is not null and p.instrument = 'options' and p.mode = :mode
          and d.features ? 'chain_context'
          and (cast(:start as date) is null or p.opened_at::date >= cast(:start as date))
          and (cast(:end as date) is null or p.opened_at::date <= cast(:end as date))
          and (cast(:desk as text) is null or p.desk_key = cast(:desk as text))
        order by p.closed_at
    """
    with engine.connect() as c:
        rows = c.execute(text(q), {"start": start, "end": end, "desk": desk, "mode": mode}).mappings().all()
    out = []
    for r in rows:
        f = r["features"] or {}
        ctx = f.get("chain_context") or {}
        if ctx.get("available"):
            out.append(Trade(r["closed_at"].date(), r["desk_key"], f.get("index_side") or "BUY",
                             float(r["net_pnl"] or 0), ctx))
    return out


def report(trades: list[Trade]) -> str:
    if not trades:
        return "No closed options trades with chain context yet. They accrue from 2026-12-02; re-run in a few weeks."
    days = sorted({t.day for t in trades})
    mid = days[len(days) // 2]
    lines = [f"{len(trades)} trades, {days[0]} to {days[-1]}; halves split at {mid}.", ""]
    for name, fn in FEATURES.items():
        groups: dict[str, list[Trade]] = defaultdict(list)
        for t in trades:
            groups[fn(t)].append(t)
        lines.append(name)
        lines.append(f"  {'bucket':22} {'trades':>6} {'win%':>5} {'net/trade':>10} {'total':>10} "
                     f"{'1st half':>10} {'2nd half':>10}")
        for b, ts in sorted(groups.items()):
            wins = sum(t.net > 0 for t in ts)
            total = sum(t.net for t in ts)
            h1 = sum(t.net for t in ts if t.day < mid)
            h2 = sum(t.net for t in ts if t.day >= mid)
            lines.append(f"  {b:22} {len(ts):>6} {100 * wins / len(ts):>4.0f}% {total / len(ts):>10,.0f} "
                         f"{total:>10,.0f} {h1:>10,.0f} {h2:>10,.0f}")
        lines.append("")
    lines.append("Trust a bucket only with ~30+ trades and the same sign in both halves.")
    return "\n".join(lines)


def main() -> None:
    from orion.db import get_engine

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="start", type=date.fromisoformat)
    ap.add_argument("--to", dest="end", type=date.fromisoformat)
    ap.add_argument("--desk")
    ap.add_argument("--mode", default="live", help="Ledger mode of the positions (live paper trading by default).")
    a = ap.parse_args()
    print(report(load(get_engine(), start=a.start, end=a.end, desk=a.desk, mode=a.mode)))


if __name__ == "__main__":
    main()
