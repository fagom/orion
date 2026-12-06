"""Strategy research: run a grid of desk variants over recorded sessions with a
chronological train/test split, so choices are made on data the result is not
judged on.

    uv run python -m orion.backtest.research --desk mcx-futures --from 2026-10-27 --to 2026-12-01

Deterministic layer only (no LLM): agents can only remove trades, so a variant
with no edge here cannot be rescued by review. Every candidate above the score
threshold is traded (the strict threshold is set equal to it).
"""

from __future__ import annotations

import argparse
import itertools
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

from orion.backtest.replay import load_recorded_futures, recorded_options_market, run_session
from orion.data.candles import IST, CandleStore, parse_history
from orion.config.schema import REVERSION_SETUPS
from orion.config.snapshot import Snapshot
from orion.firm.market import ReplayMarket


@dataclass(frozen=True)
class Variant:
    name: str
    setup: str
    timeframe: str
    window: str  # "day", "evening" or "usopen" (see WINDOW_OPEN)
    stop_atr: float | None  # None: the setup's own (structure setups place the stop beyond the structure)
    target_r: float | None
    exit: str = "fixed"
    context: str = "none"  # none | index | rs | range (see CONTEXTS)
    setup_params: tuple = ()  # ((field, value), ...) applied to the setup's config


#: Market-context filters (desk settings) a variant can switch on.
CONTEXTS: dict[str, dict] = {
    "none": {},
    "index": {"index_filter": True},
    "rs": {"index_filter": True, "relative_strength": True},
    "range": {"reversion_range_only": True},
    # The instrument's own context (no index needed; for MCX and other non-equity desks).
    "htf": {"htf_gate": True},
    "day": {"day_trend_filter": True},
    "vol": {"vol_band_filter": True},
    "htfday": {"htf_gate": True, "day_trend_filter": True},
    "all": {"htf_gate": True, "day_trend_filter": True, "vol_band_filter": True},
}
INDEX_CONTEXTS = ("index", "rs", "range")
WINDOW_OPEN = {"evening": "17:00", "usopen": "20:00"}
REVERSION_STRETCH = (1.5, 2.0, 2.5)


#: Exit styles (desk exit settings). "far" removes the fixed target so the trail decides the exit.
EXITS: dict[str, dict] = {
    "fixed": {},
    "be1": {"breakeven_at_r": 1.0},
    "trail": {"partial_at_r": 1.0, "partial_pct": 50, "breakeven_at_r": 1.0, "trail_start_r": 1.5, "trail_r": 1.0,
              "far": True},
    # Pure trailing stops (no partial): breakeven at 1R, then the stop follows the best price; far target.
    "trailsl": {"breakeven_at_r": 1.0, "trail_start_r": 1.5, "trail_r": 1.0, "far": True},
    "trailsl_tight": {"breakeven_at_r": 1.0, "trail_start_r": 1.0, "trail_r": 0.75, "far": True},
    "time": {"breakeven_at_r": 1.0, "time_stop_bars": 6, "time_stop_min_r": 0.5},
}
_EXIT_FIELDS = ("breakeven_at_r", "partial_at_r", "trail_start_r", "time_stop_bars")
STRUCTURE_SETUPS = ("liquidity_sweep", "sd_zone", "fvg")


@dataclass
class Stats:
    trades: int
    net: float
    gross: float
    charges: float
    win_rate: float
    expectancy: float
    profit_factor: float
    max_drawdown: float
    by_symbol: dict[str, float]
    t_stat: float = 0.0

    @staticmethod
    def of(trades: list[dict]) -> Stats:
        trades = _merge_partials(trades)
        nets = [t["net_pnl"] or 0 for t in trades]
        wins = [n for n in nets if n > 0]
        losses = [n for n in nets if n <= 0]
        equity, peak, dd = 0.0, 0.0, 0.0
        for n in nets:
            equity += n
            peak = max(peak, equity)
            dd = min(dd, equity - peak)
        by: dict[str, float] = {}
        for t in trades:
            k = t.get("underlying") or t["symbol"]
            by[k] = by.get(k, 0) + (t["net_pnl"] or 0)
        return Stats(
            trades=len(nets), net=sum(nets), gross=sum(t["gross_pnl"] or 0 for t in trades),
            charges=sum(t["charges"] or 0 for t in trades),
            win_rate=len(wins) / len(nets) if nets else 0.0,
            expectancy=sum(nets) / len(nets) if nets else 0.0,
            profit_factor=sum(wins) / -sum(losses) if losses and sum(losses) < 0 else float("inf") if wins else 0.0,
            max_drawdown=dd, by_symbol=by, t_stat=_t(nets),
        )


def _merge_partials(trades: list[dict]) -> list[dict]:
    """A partial exit is booked as its own row; for statistics it is part of the same trade."""
    out: dict[str, dict] = {}
    for t in trades:
        k = t.get("decision_id") or t["id"]
        if k not in out:
            out[k] = dict(t)
        else:
            for f in ("net_pnl", "gross_pnl", "charges"):
                out[k][f] = (out[k][f] or 0) + (t[f] or 0)
    return list(out.values())


def _t(xs: list[float]) -> float:
    """Mean / standard error: below ~2 the expectancy is indistinguishable from zero."""
    n = len(xs)
    if n < 2:
        return 0.0
    mean = sum(xs) / n
    var = sum((x - mean) ** 2 for x in xs) / (n - 1)
    return mean / (var ** 0.5 / n ** 0.5) if var > 0 else 0.0


def default_grid(timeframes: list[str] | None = None, setups: list[str] | None = None,
                 windows: list[str] | None = None, exits: list[str] | None = None,
                 contexts: list[str] | None = None) -> list[Variant]:
    out = []
    risk = [(1.5, 2.0), (2.0, 1.5), (1.0, 3.0)]
    for setup, tf, window, ex, ctx in itertools.product(setups or ["ema_pullback", "orb"], timeframes or ["5m", "15m"],
                                                        windows or ["day", "evening"], exits or ["fixed"],
                                                        contexts or ["none"]):
        reverting = setup in REVERSION_SETUPS
        if (ctx == "range") != reverting and ctx != "none":
            continue  # "range" filters fades; "index"/"rs" filter trend setups
        tag = "" if ctx == "none" else f"/{ctx}"
        if reverting:
            for k in REVERSION_STRETCH:
                out.append(Variant(f"{setup}/{tf}/{window}/stretch{k}/{ex}{tag}", setup, tf, window, None, None, ex,
                                   ctx, (("stretch_atr", k),)))
            continue
        if setup in STRUCTURE_SETUPS:
            out.append(Variant(f"{setup}/{tf}/{window}/{ex}{tag}", setup, tf, window, None, None, ex, ctx))
            continue
        for stop, tgt in risk:
            out.append(Variant(f"{setup}/{tf}/{window}/stop{stop}/R{tgt}/{ex}{tag}", setup, tf, window, stop, tgt,
                               ex, ctx))
    if timeframes is None and setups is None:  # slower trend-following (held up in earlier crypto research)
        for stop, tgt in risk:
            out.append(Variant(f"ema_pullback/1h/day/stop{stop}/R{tgt}", "ema_pullback", "1h", "day", stop, tgt))
    return out


def apply(snap: Snapshot, desk_key: str, v: Variant) -> Snapshot:
    desk = snap.desks[desk_key]
    htf = {"1m": "15m", "5m": "1h", "15m": "1h", "1h": "D"}[v.timeframe]
    exit_cfg = dict(EXITS[v.exit])
    far = exit_cfg.pop("far", False)
    desk = desk.model_copy(update={
        "setups": [v.setup], "timeframe": v.timeframe, "htf_timeframe": htf,
        "stop_atr": v.stop_atr, "target_r": 5.0 if far else v.target_r,
        # Evening: MCX is most active after the US open; the ORB range then forms at 17:00. "usopen": the range
        # forms at the US cash open (20:00 IST while the US is on standard time, Nov-Mar).
        "session_open": WINDOW_OPEN.get(v.window, desk.session_open),
        **{f: None for f in _EXIT_FIELDS}, **exit_cfg,
    })
    desk = desk.model_copy(update={**CONTEXTS[v.context], "market_index": desk.market_index or
                                   ("NIFTY" if v.context in INDEX_CONTEXTS else None)})
    setups = dict(snap.setups)
    if v.setup_params:
        setups[v.setup] = setups[v.setup].model_copy(update=dict(v.setup_params))
    if far and v.setup in STRUCTURE_SETUPS:  # let the trail run instead of stopping at the next level
        setups[v.setup] = setups[v.setup].model_copy(update={"structure_target": False})
    if v.setup == "orb":
        until = {"evening": "21:00", "usopen": "22:30"}.get(v.window, "13:00")
        setups["orb"] = setups["orb"].model_copy(update={"valid_until": until})
    scoring = snap.scoring.model_copy(update={"strict_threshold": snap.scoring.score_threshold})
    return replace(snap, desks={**snap.desks, desk_key: desk}, setups=setups, scoring=scoring)


EQUITY_INTERVALS = ("1m", "5m", "1h")
MARKET_INDEX = "NIFTY"


def prefetch_equity(engine, snap: Snapshot, desk_key: str, first: date, last: date, warmup: int, client=None,
                    chunk_days: int = 10, progress=print) -> None:
    """Stocks are not recorded every evening like derivatives; pull their history from OpenAlgo once and
    keep it in the candle store, so the stock desk can be researched like the others."""
    from orion.data.openalgo_client import OpenAlgoReadClient
    client = client or OpenAlgoReadClient()
    desk = snap.desks[desk_key]
    store = CandleStore(engine)
    for sym, exch in [*((w, desk.exchange) for w in desk.watchlist), (MARKET_INDEX, "NSE_INDEX")]:
        for iv in EQUITY_INTERVALS:
            d = first - timedelta(days=warmup)
            while d <= last:
                e = min(d + timedelta(days=chunk_days), last + timedelta(days=1))
                try:
                    store.upsert(sym, exch, iv, parse_history(client.history(sym, exch, iv, d.isoformat(),
                                                                             e.isoformat())))
                except Exception as exc:  # noqa: BLE001 - a gap in one symbol should not stop the run
                    progress(f"  ! {sym} {iv} {d}: {exc}")
                d = e
        progress(f"  fetched {sym}")


def load_equity_bars(engine, snap: Snapshot, desk_key: str, day: date, warmup: int):
    desk = snap.desks[desk_key]
    store = CandleStore(engine)
    anchor = desk.session_open or snap.firm.market_open
    start = datetime.combine(day - timedelta(days=warmup), time(0, 0), IST)
    end = datetime.combine(day + timedelta(days=1), time(0, 0), IST)
    bars = {}
    for sym in desk.watchlist:
        for iv in {desk.timeframe, desk.htf_timeframe, "1m"}:
            bars[(sym, iv)] = store.load_or_resample(sym, desk.exchange, iv, start, end, session_open=anchor)
    for iv in {desk.timeframe, "1m"}:  # market context
        bars[(MARKET_INDEX, iv)] = store.load_or_resample(MARKET_INDEX, "NSE_INDEX", iv, start, end,
                                                          session_open=anchor)
    return bars, None


def evaluate(engine, snap: Snapshot, desk_key: str, variants: list[Variant], sessions: list[date],
             warmup: int, progress=print) -> dict[str, list[tuple[date, list[dict]]]]:
    """variant name -> [(session, trades)]. Bars are loaded once per session and timeframe."""
    cache: dict[tuple[date, str], tuple] = {}
    results: dict[str, list[tuple[date, list[dict]]]] = {v.name: [] for v in variants}
    for i, v in enumerate(variants, 1):
        vsnap = apply(snap, desk_key, v)
        for day in sessions:
            key = (day, v.timeframe)
            if key not in cache:
                if vsnap.desks[desk_key].instrument == "options":
                    m, _ = recorded_options_market(engine, vsnap, desk_key, day, warmup)
                    cache[key] = (m._bars, None)
                elif vsnap.desks[desk_key].instrument == "equity":
                    cache[key] = load_equity_bars(engine, vsnap, desk_key, day, warmup)
                else:
                    cache[key] = load_recorded_futures(engine, vsnap, desk_key, day, warmup)
            bars, expiries = cache[key]
            if not any(not df.empty and (df.index.date == day).any() for df in bars.values()):
                continue
            picker = None
            if vsnap.desks[desk_key].instrument == "options":
                market, picker = recorded_options_market(engine, vsnap, desk_key, day, warmup)
            else:
                market = ReplayMarket(bars, "1m")
            report, _ = run_session(vsnap, desk_key, day, market, None, expiries, picker)
            results[v.name].append((day, report.trades))
        progress(f"  [{i}/{len(variants)}] {v.name}")
    return results


def table(variants: list[Variant], results, split: date) -> str:
    rows = []
    for v in variants:
        train = Stats.of([t for d, ts in results[v.name] if d < split for t in ts])
        test = Stats.of([t for d, ts in results[v.name] if d >= split for t in ts])
        rows.append((v, train, test))
    rows.sort(key=lambda r: r[1].expectancy, reverse=True)  # rank on TRAIN only
    head = (f"{'variant':<38}{'TRAIN n':>8}{'net ₹':>10}{'exp ₹':>8}{'PF':>6}{'win':>6}"
            f"{'  │ TEST n':>10}{'net ₹':>10}{'exp ₹':>8}{'PF':>6}{'gross ₹':>10}{'t':>6}")
    lines = [head, "─" * len(head)]
    width = max(38, *(len(v.name) + 2 for v in variants))
    head = head.replace(f"{'variant':<38}", f"{'variant':<{width}}")
    lines = [head, "─" * len(head)]
    for v, tr, te in rows:
        pf = lambda s: "inf" if s.profit_factor == float("inf") else f"{s.profit_factor:.2f}"  # noqa: E731
        lines.append(f"{v.name:<{width}}{tr.trades:>8}{tr.net:>10,.0f}{tr.expectancy:>8,.0f}{pf(tr):>6}{tr.win_rate:>6.0%}"
                     f"{'  │ ':>4}{te.trades:>6}{te.net:>10,.0f}{te.expectancy:>8,.0f}{pf(te):>6}{te.gross:>10,.0f}"
                     f"{te.t_stat:>6.1f}")
    return "\n".join(lines)


def main() -> None:
    from orion.config.snapshot import load_snapshot
    from orion.config.store import ConfigStore
    from orion.db import get_engine

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--desk", required=True)
    ap.add_argument("--from", dest="start", required=True, type=date.fromisoformat)
    ap.add_argument("--to", dest="end", required=True, type=date.fromisoformat)
    ap.add_argument("--train", type=float, default=0.6, help="Share of sessions used for training (by date).")
    ap.add_argument("--timeframes", help="Comma-separated, e.g. 1m,5m,15m (default: 5m,15m plus 1h).")
    ap.add_argument("--setups", help="Comma-separated setup keys (default: ema_pullback,orb).")
    ap.add_argument("--windows", help="Comma-separated: day,evening,usopen (default: day,evening).")
    ap.add_argument("--exits", help=f"Comma-separated exit styles: {','.join(EXITS)} (default: fixed).")
    ap.add_argument("--contexts", help=f"Comma-separated market-context filters: {','.join(CONTEXTS)} (default: none).")
    ap.add_argument("--no-fetch", action="store_true", help="Stock desk: use the candles already stored.")
    args = ap.parse_args()

    engine = get_engine()
    snap = load_snapshot(ConfigStore(engine))
    days = [args.start + timedelta(days=i) for i in range((args.end - args.start).days + 1)]
    days = [d for d in days if d.weekday() < 5]
    split = days[int(len(days) * args.train)]
    split_arg = lambda v: v.split(",") if v else None  # noqa: E731
    variants = default_grid(split_arg(args.timeframes), split_arg(args.setups), split_arg(args.windows),
                            split_arg(args.exits), split_arg(args.contexts))
    print(f"{len(variants)} variants × {len(days)} weekdays; train < {split} ≤ test")
    warmup = max(10, snap.routines.history_days * 4)
    if snap.desks[args.desk].instrument == "equity" and not args.no_fetch:
        prefetch_equity(engine, snap, args.desk, days[0], days[-1], warmup)
    results = evaluate(engine, snap, args.desk, variants, days, warmup=warmup)
    print(table(variants, results, split))


if __name__ == "__main__":
    main()
