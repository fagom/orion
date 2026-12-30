"""Test one proposed desk change on recorded sessions, against the desk as it is today.

Both versions trade the same sessions through the same pipeline (orion.backtest.replay) with the same fills and
charges. Sessions are split by date: the change must hold up in the earlier part and again in the later part, whose
replay the researcher is never shown. No LLM runs here: agents can only remove trades, so the comparison is of the rules.

Runs as its own process (`python -m orion.research.validate`, JSON on stdin and stdout) at low priority, so hours of
replay never slow the live scanner or its stop checks.
"""

from __future__ import annotations

import json
import os
import sys
from collections import OrderedDict
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import Engine

from orion.backtest.replay import run_session
from orion.backtest.research import Stats, _merge_partials, _t
from orion.config.schema import DeskConfig
from orion.config.snapshot import Snapshot
from orion.data.candles import IST, CandleStore
from orion.data.recorder import MCX_MINIS
from orion.firm.instruments import RecordedExpiries, RecordedOptionPicker, resolve
from orion.firm.market import ReplayMarket

#: Desk settings the researcher may propose. All shape when to enter and how to exit; none touches capital, lots,
#: loss limits or what is traded.
TUNABLE_FIELDS = ("stop_atr", "target_r", "breakeven_at_r", "trail_start_r", "trail_r", "time_stop_bars",
                  "htf_gate", "day_trend_filter", "vol_band_filter")

#: Share of sessions (oldest first) in the first check; the rest is the later, unseen check.
EARLY_SHARE = 0.6

#: The change's edge per session over its standard error. 1.65: luck alone would pass this about 1 time in 20.
MIN_T = 1.65


class RecordedBars:
    """Recorded candles for one desk, each contract read once and then sliced per session."""

    def __init__(self, engine: Engine, first: date, last: date, session_open: str, keep: int = 250):
        self.store = CandleStore(engine)
        self.start = datetime.combine(first, time(0, 0), IST)
        self.end = datetime.combine(last + timedelta(days=1), time(0, 0), IST)
        self.session_open = session_open
        self._full: OrderedDict[tuple[str, str, str], pd.DataFrame] = OrderedDict()
        self.keep = keep  # contracts held in memory

    def full(self, symbol: str, exchange: str, interval: str) -> pd.DataFrame:
        key = (symbol, exchange, interval)
        if key not in self._full:
            self._full[key] = self.store.load_or_resample(symbol, exchange, interval, self.start, self.end,
                                                          session_open=self.session_open)
            if len(self._full) > self.keep:
                self._full.popitem(last=False)
        else:
            self._full.move_to_end(key)
        return self._full[key]

    def window(self, symbol: str, exchange: str, interval: str, day: date, days: int) -> pd.DataFrame:
        df = self.full(symbol, exchange, interval)
        lo = datetime.combine(day - timedelta(days=days), time(0, 0), IST)
        hi = datetime.combine(day + timedelta(days=1), time(0, 0), IST)
        return df.iloc[df.index.searchsorted(lo):df.index.searchsorted(hi)]


class Replayer:
    """Replays one options desk over recorded sessions, for any version of its settings."""

    def __init__(self, engine: Engine, snap: Snapshot, desk_key: str, first: date, last: date,
                 lots: dict[str, float]):
        self.desk_key = desk_key
        self.warmup = max(10, snap.routines.history_days * 4)
        self.data = RecordedBars(engine, first - timedelta(days=self.warmup), last, snap.session(desk_key).open)
        self.expiries = RecordedExpiries(engine)
        self.picker = ResearchPicker(engine, lots)

    def trades(self, snap: Snapshot, day: date) -> list[dict] | None:
        """The day's trades, or None when nothing was recorded for the desk's underlyings that day."""
        desk = snap.desks[self.desk_key]
        probe = datetime.combine(day, time(9, 0), IST)
        bars: dict[tuple[str, str], pd.DataFrame] = {}
        exchange_of: dict[str, str] = {}
        for name in desk.watchlist:
            t = resolve(snap, desk, name, probe, self.expiries)
            if t is None:
                continue
            exchange_of[t.symbol] = t.exchange
            for iv in {desk.timeframe, desk.htf_timeframe}:
                bars[(t.symbol, iv)] = self.data.window(t.symbol, t.exchange, iv, day, self.warmup)
        if not any(len(df) and df.index[-1].date() == day for df in bars.values()):
            return None

        def loader(symbol: str, interval: str) -> pd.DataFrame:
            exch = exchange_of.get(symbol) or option_exchange(desk, symbol)
            return self.data.window(symbol, exch, interval, day, 0)

        report, _ = run_session(snap, self.desk_key, day, ReplayMarket(bars, "1m", loader=loader), None,
                                self.expiries, self.picker)
        return _merge_partials(report.trades)


def option_exchange(desk: DeskConfig, symbol: str) -> str:
    if desk.exchange == "MCX":
        return "MCX"
    return "BFO" if symbol.startswith(("SENSEX", "BANKEX")) else "NFO"


def replay_snapshot(snap: Snapshot, desk_key: str, changes: dict[str, Any] | None = None) -> Snapshot:
    """The config to replay: the desk with `changes`, and every signal over the score threshold traded."""
    desk = DeskConfig.model_validate({**snap.desks[desk_key].model_dump(), **(changes or {})})
    scoring = snap.scoring.model_copy(update={"strict_threshold": snap.scoring.score_threshold})
    return replace(snap, desks={**snap.desks, desk_key: desk}, scoring=scoring)


class ResearchPicker(RecordedOptionPicker):
    """The recorded contract nearest the money, in the mini contract when the desk prefers it (as the live desk
    does), with the broker's lot sizes for stocks. The live Options Strategist picks among strikes; a replay
    cannot, so both sides of a comparison buy the same fixed strike."""

    def pick(self, underlying, side, spot, now, desk):
        mini = MCX_MINIS.get(underlying)
        if mini and desk.option_include_minis and desk.option_prefer_mini:
            found = super().pick(mini, side, spot, now, desk)
            if found is not None:
                return found
        return super().pick(underlying, side, spot, now, desk)


# ------------------------------------------------------------------ results --

def _summary(days: list[tuple[date, list[dict]]]) -> dict[str, Any]:
    s = Stats.of([t for _, ts in days for t in ts])
    return {"sessions": len(days), "trades": s.trades, "net": round(s.net), "per_trade": round(s.expectancy),
            "win_rate": round(s.win_rate, 3), "max_drawdown": round(s.max_drawdown)}


def breakdown(days: list[tuple[date, list[dict]]]) -> dict[str, Any]:
    """Where a desk's replayed trades made and lost money."""
    trades = [t for _, ts in days for t in ts]
    out: dict[str, Any] = {}
    for name, key in {
        "by_exit": lambda t: t["exit_reason"], "by_instrument": lambda t: t["underlying"] or t["symbol"],
        "by_entry_hour": lambda t: f"{t['opened_at'].astimezone(IST):%H}:00",
        "by_direction": lambda t: "call" if t["symbol"].endswith("CE") else "put",
    }.items():
        groups: dict[str, list[float]] = {}
        for t in trades:
            groups.setdefault(str(key(t)), []).append(float(t["net_pnl"] or 0))
        out[name] = {k: {"trades": len(v), "net": round(sum(v)), "wins": sum(x > 0 for x in v)}
                     for k, v in sorted(groups.items())}
    return out


def split_days(days: list[date]) -> tuple[list[date], list[date]]:
    cut = int(len(days) * EARLY_SHARE)
    return days[:cut], days[cut:]


def judge(current: dict[date, list[dict]], changed: dict[date, list[dict]], min_trades: int) -> dict[str, Any]:
    """Compare the two versions session by session. A change passes only if it earns more per session in the early
    sessions and in the later ones, makes money after charges in the later ones, does not deepen the worst losing
    run by more than a quarter, and its edge over the current desk is unlikely to be luck."""
    traded = [d for d in sorted(current) if current[d] or changed.get(d)]
    days = [d for d in sorted(current) if traded and d >= traded[0]]  # before the first trade nothing was recorded
    early, late = split_days(days)
    pick = lambda src, ds: [(d, src.get(d) or []) for d in ds]  # noqa: E731
    net = lambda ts: sum(float(t["net_pnl"] or 0) for t in ts)  # noqa: E731
    diffs = [net(changed.get(d) or []) - net(current[d]) for d in days]
    t_stat = _t(diffs)
    out: dict[str, Any] = {
        "from": days[0].isoformat() if days else None, "to": days[-1].isoformat() if days else None,
        "split": late[0].isoformat() if late else None,
        "current": {"early": _summary(pick(current, early)), "late": _summary(pick(current, late)),
                    "all": _summary(pick(current, days))},
        "changed": {"early": _summary(pick(changed, early)), "late": _summary(pick(changed, late)),
                    "all": _summary(pick(changed, days))},
        "t_stat": round(t_stat, 2),
    }
    cur, new = out["current"], out["changed"]
    fewest = min(cur["all"]["trades"], new["all"]["trades"])
    out["enough_trades"] = fewest >= min_trades
    checks = [
        ("Better in the earlier sessions", new["early"]["net"] > cur["early"]["net"]),
        ("Better in the later sessions", new["late"]["net"] > cur["late"]["net"]),
        ("Makes money in the later sessions", new["late"]["net"] > 0),
        ("Worst losing run not much deeper", new["all"]["max_drawdown"] >= 1.25 * cur["all"]["max_drawdown"]),
        ("Unlikely to be luck", t_stat >= MIN_T),
    ]
    out["checks"] = [{"label": label, "ok": bool(ok)} for label, ok in checks]
    out["passed"] = out["enough_trades"] and all(ok for _, ok in checks)
    return out


# ------------------------------------------------------------------ process --

def run_job(engine: Engine, snap: Snapshot, job: dict[str, Any]) -> dict[str, Any]:
    """{desk_key, first, last, min_trades, lots, variants: [changes]} -> the current desk's replay, and one
    comparison per variant."""
    key = job["desk_key"]
    first, last = date.fromisoformat(job["first"]), date.fromisoformat(job["last"])
    lots = {k: c.multiplier for k, c in snap.contracts.items()} | dict(job.get("lots") or {})
    desk = snap.desks[key]
    known = [w for w in desk.watchlist if w.upper() in lots]  # an unknown lot size would make its P&L meaningless
    snap = replace(snap, desks={**snap.desks, key: desk.model_copy(update={"watchlist": known})})
    rep = Replayer(engine, snap, key, first, last, lots)

    def play(changes: dict[str, Any] | None, days: list[date]) -> dict[date, list[dict]]:
        s = replay_snapshot(snap, key, changes)
        out = {}
        for d in days:
            trades = rep.trades(s, d)
            if trades is not None:
                out[d] = trades
        return out

    weekdays = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    current = play(None, [d for d in weekdays if d.weekday() < 5])
    days = [d for d in sorted(current) if any(current[x] for x in current if x <= d)]
    early, _ = split_days(days)
    early_days = [(d, current[d]) for d in early]
    return {
        "sessions": len(days), "left_out": sorted(set(desk.watchlist) - set(known)),
        # Only the earlier sessions are described to the researcher; the later ones are kept to check its ideas.
        "early": {**_summary(early_days), **breakdown(early_days)},
        "tests": [judge(current, play(v, sorted(current)), int(job["min_trades"])) for v in job.get("variants") or []],
    }


def _stand_back() -> None:
    """Yield the CPU to the live firm, and be the process the kernel stops first if memory runs short."""
    try:
        os.nice(15)
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass


def main() -> None:
    from orion.config.snapshot import load_snapshot
    from orion.config.store import ConfigStore
    from orion.db import get_engine

    _stand_back()
    job = json.load(sys.stdin)
    engine = get_engine()
    json.dump(run_job(engine, load_snapshot(ConfigStore(engine)), job), sys.stdout)


if __name__ == "__main__":
    main()
