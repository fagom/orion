"""Replay one or more past sessions through the full intraday pipeline.

    uv run python -m orion.backtest.replay --desk largecap-intraday --date 2026-11-28
    uv run python -m orion.backtest.replay --desk largecap-intraday --date 2026-11-28 --agents   # real LLM, costs money

Bars come from OpenAlgo (read-only) and are cached in Postgres. Fills happen at
the next bar's open plus slippage; stops and targets are checked against each
bar's high and low (stop first if both are touched). Without --agents the
review step uses the deterministic strict threshold.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import pandas as pd

from orion.config.snapshot import Snapshot, load_snapshot
from orion.config.store import ConfigStore
from orion.data.candles import IST, CandleStore, interval_delta, parse_history
from orion.firm.instruments import (
    ExpirySource,
    OptionPicker,
    RecordedExpiries,
    RecordedOptionPicker,
    resolve,
)
from orion.firm.intraday import IntradayEngine
from orion.firm.ledger import MemoryLedger
from orion.firm.market import ReplayMarket
from orion.firm.review import Reviewer


def _hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


@dataclass
class ReplayReport:
    session: date
    decisions: int
    filled: int
    vetoed: int
    blocked: int
    trades: list[dict]
    gross: float
    charges: float
    net: float
    llm_cost: float
    agent_stats: list[str] = None  # type: ignore[assignment]
    verdicts: list[str] = None  # type: ignore[assignment]

    def summary(self) -> str:
        lines = [f"Session {self.session}: {self.decisions} decisions, {self.filled} filled, "
                 f"{self.vetoed} vetoed, {self.blocked} blocked"]
        for t in self.trades:
            lines.append(f"  {t['opened_at']:%H:%M} {t['side']:4} {t['qty']:>5} {t['symbol']:<12} "
                         f"{t['entry_price']:>9.2f} → {t['exit_price']:>9.2f} ({t['exit_reason']:<10}) "
                         f"net {t['net_pnl']:>9.2f}")
        lines.append(f"Gross {self.gross:,.2f}  charges {self.charges:,.2f}  net {self.net:,.2f}  "
                     f"LLM ${self.llm_cost:.4f}")
        if self.agent_stats:
            lines += ["Agent runs:", *self.agent_stats]
        if self.verdicts:
            lines += ["Verdicts:", *self.verdicts]
        return "\n".join(lines)


def run_session(snap: Snapshot, desk_key: str, session: date, market: ReplayMarket,
                reviewer_factory=None, expiries: ExpirySource | None = None,
                option_picker: OptionPicker | None = None, bans=None) -> tuple[ReplayReport, MemoryLedger]:
    from orion.firm.stock_checks import StaticBans

    ledger = MemoryLedger(mode="replay")
    reviewer = reviewer_factory(ledger) if reviewer_factory else None
    # Past F&O ban lists are not kept, so replays assume no stock was banned unless a list is given.
    engine = IntradayEngine(ledger, market, reviewer, expiries, option_picker,
                            bans=bans if bans is not None else StaticBans(set()))
    desk = snap.desks[desk_key]
    ses = snap.session(desk_key)
    step = interval_delta(desk.timeframe)
    open_t = datetime.combine(session, _hhmm(ses.open), IST)
    t = open_t + step
    close = datetime.combine(session, _hhmm(ses.close), IST)
    square_off = datetime.combine(session, _hhmm(ses.square_off), IST)
    # Positions are managed every minute (trailing stops and partials need it); scans run at bar closes.
    tick = min(step, interval_delta(market.fill_interval))
    while t <= close:
        engine.monitor(snap, t)
        if t < square_off and (t - open_t) % step == timedelta(0):
            engine.scan(snap, desk_key, t)
        t += tick
    engine.monitor(snap, max(square_off, close))

    trades = [p.__dict__ for p in sorted(ledger.positions.values(), key=lambda p: p.opened_at)]
    statuses = [d["status"] for d in ledger.decisions.values()]
    report = ReplayReport(
        session=session, decisions=len(statuses), filled=statuses.count("filled"),
        vetoed=statuses.count("vetoed"), blocked=statuses.count("blocked"), trades=trades,
        gross=round(sum(p["gross_pnl"] or 0 for p in trades), 2),
        charges=round(sum(p["charges"] or 0 for p in trades), 2),
        net=round(sum(p["net_pnl"] or 0 for p in trades), 2),
        llm_cost=round(sum(r.cost_usd for r in ledger.agent_runs.values()), 6),
        agent_stats=_agent_stats(ledger),
        verdicts=_verdicts(ledger),
    )
    return report, ledger


def _agent_stats(ledger: MemoryLedger) -> list[str]:
    by: dict[tuple[str, str], list] = {}
    for r in ledger.agent_runs.values():
        by.setdefault((r.agent_key, r.purpose), []).append(r)
    out = []
    for (agent, purpose), runs in sorted(by.items()):
        ok = [r for r in runs if r.status == "succeeded"]
        lat = sorted(r.latency_ms or 0 for r in runs)
        out.append(f"  {agent:<18} {purpose:<11} {len(runs):>3} runs  {len(runs) - len(ok)} failed  "
                   f"p50 {lat[len(lat) // 2]} ms  max {lat[-1]} ms  ${sum(r.cost_usd for r in runs):.4f}")
        out += [f"    ! {r.error}" for r in runs if r.status != "succeeded"][:3]
    return out


def _verdicts(ledger: MemoryLedger) -> list[str]:
    out = []
    for d in sorted(ledger.decisions.values(), key=lambda d: d["bar_ts"]):
        steps = d.get("review", {}).get("steps", [])
        path = " → ".join(f"{s['agent_key'] or 'rule'}:{s['outcome']}" + (f"×{s['multiplier']}" if s['outcome'] == 'reduce' else "")
                          for s in steps)
        out.append(f"  {d['bar_ts']:%H:%M} {d['symbol']:<11} {d['side']:4} score {d['score']:5.1f}  {d['status']:<8} {path}")
    return out


def load_bars(client, candles: CandleStore | None, symbols: list[str], exchange: str, intervals: list[str],
              session: date, warmup_days: int) -> dict[tuple[str, str], pd.DataFrame]:
    out = {}
    start = (session - timedelta(days=warmup_days)).isoformat()
    for sym in symbols:
        for iv in intervals:
            # End date is exclusive for some intervals (Dhan 1h): ask through the next day.
            end = (session + timedelta(days=1)).isoformat()
            bars = parse_history(client.history(sym, exchange, iv, start, end))
            bars = bars[bars.index.date <= session]
            out[(sym, iv)] = bars
            if candles is not None:
                candles.upsert(sym, exchange, iv, bars)
    return out


def load_recorded_futures(engine, snap: Snapshot, desk_key: str, session: date,
                          warmup_days: int) -> tuple[dict[tuple[str, str], pd.DataFrame], RecordedExpiries]:
    """Bars for the contract each futures watchlist name resolves to on `session`, from the recorder."""
    desk = snap.desks[desk_key]
    expiries = RecordedExpiries(engine)
    candles = CandleStore(engine)
    start = datetime.combine(session - timedelta(days=warmup_days), time(0, 0), IST)
    end = datetime.combine(session + timedelta(days=1), time(0, 0), IST)
    out: dict[tuple[str, str], pd.DataFrame] = {}
    probe = datetime.combine(session, _hhmm(snap.session(desk_key).open), IST)
    for name in desk.watchlist:
        tradable = resolve(snap, desk, name, probe, expiries)
        if tradable is None:
            print(f"  ! {name}: no recorded contract or contract spec for {session}")
            continue
        for iv in {desk.timeframe, desk.htf_timeframe, "1m"}:  # 1m: fills and position management
            # Missing intervals (the recorder keeps 1m/5m) are resampled, anchored at the exchange's day start.
            anchor = snap.desks[desk_key].session_open or snap.firm.market_open
            out[(tradable.symbol, iv)] = candles.load_or_resample(tradable.symbol, desk.exchange, iv, start, end,
                                                                  session_open=anchor)
    return out, expiries


def recorded_options_market(engine, snap: Snapshot, desk_key: str, session: date,
                            warmup_days: int) -> tuple[ReplayMarket, RecordedOptionPicker]:
    """Index bars for the desk's underlyings, and option bars loaded on demand when a strike is picked."""
    from orion.data.recorder import exchanges_for

    desk = snap.desks[desk_key]
    candles = CandleStore(engine)
    start = datetime.combine(session - timedelta(days=warmup_days), time(0, 0), IST)
    end = datetime.combine(session + timedelta(days=1), time(0, 0), IST)
    anchor = desk.session_open or snap.firm.market_open
    bars: dict[tuple[str, str], pd.DataFrame] = {}
    for name in desk.watchlist:
        idx_exchange, _ = exchanges_for(name)
        for iv in {desk.timeframe, desk.htf_timeframe}:
            bars[(name, iv)] = candles.load_or_resample(name, idx_exchange, iv, start, end, session_open=anchor)

    def loader(symbol: str, interval: str) -> pd.DataFrame:
        exch = "BFO" if symbol.startswith(("SENSEX", "BANKEX")) else "NFO"
        return candles.load_or_resample(symbol, exch, interval, start, end, session_open=anchor)

    lots = {k: c.multiplier for k, c in snap.contracts.items()}
    return ReplayMarket(bars, "1m", loader=loader), RecordedOptionPicker(engine, lots)


def main() -> None:
    from orion.data.openalgo_client import OpenAlgoReadClient
    from orion.db import get_engine
    from orion.llm.gateway import AnthropicAdapter, Gateway
    from orion.settings import get_settings

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--desk", required=True)
    ap.add_argument("--date", type=date.fromisoformat, help="One session.")
    ap.add_argument("--from", dest="start", type=date.fromisoformat, help="First session of a range.")
    ap.add_argument("--to", dest="end", type=date.fromisoformat, help="Last session of a range (default: --from).")
    ap.add_argument("--agents", action="store_true", help="Use real LLM agents (billed).")
    args = ap.parse_args()

    if not args.date and not args.start:
        ap.error("give --date or --from/--to")
    engine = get_engine()
    snap = load_snapshot(ConfigStore(engine))
    desk = snap.desks[args.desk]
    factory = None
    if args.agents:
        key = get_settings().anthropic_api_key.get_secret_value() or None
        gateway = Gateway({"anthropic": AnthropicAdapter(key)})
        factory = lambda ledger: Reviewer(gateway, ledger)  # noqa: E731

    first = args.date or args.start
    last = args.date or args.end or args.start
    sessions = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    sessions = [d for d in sessions if d.weekday() < 5]
    warmup = max(10, snap.routines.history_days * 4)
    reports: list[ReplayReport] = []
    for day in sessions:
        expiries = picker = None
        if desk.instrument == "options":
            market, picker = recorded_options_market(engine, snap, args.desk, day, warmup)
            bars = market._bars
        elif desk.instrument == "futures":
            bars, expiries = load_recorded_futures(engine, snap, args.desk, day, warmup)
            market = ReplayMarket(bars, "1m")
        else:
            with OpenAlgoReadClient() as client:
                bars = load_bars(client, CandleStore(engine), desk.watchlist, desk.exchange,
                                 [desk.timeframe, desk.htf_timeframe], day, warmup_days=warmup)
            market = ReplayMarket(bars, desk.timeframe)
        if not any(not df.empty and (df.index.date == day).any() for df in bars.values()):
            continue  # holiday or no data
        report, _ = run_session(snap, args.desk, day, market, factory, expiries, picker)
        reports.append(report)
        if len(sessions) == 1:
            print(report.summary())
    if len(sessions) > 1:
        print(range_summary(reports))


def range_summary(reports: list[ReplayReport]) -> str:
    trades = [t for r in reports for t in r.trades]
    nets = [t["net_pnl"] or 0 for t in trades]
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n <= 0]
    lines = [f"{'Session':<12}{'Dec':>5}{'Fill':>6}{'Net ₹':>12}"]
    for r in reports:
        lines.append(f"{r.session.isoformat():<12}{r.decisions:>5}{r.filled:>6}{r.net:>12,.0f}")
    total = sum(r.net for r in reports)
    lines.append("-" * 35)
    lines.append(f"{len(reports)} sessions, {len(trades)} trades, net ₹{total:,.0f} "
                 f"(gross ₹{sum(r.gross for r in reports):,.0f}, charges ₹{sum(r.charges for r in reports):,.0f})")
    if trades:
        lines.append(f"Win rate {len(wins) / len(trades):.0%}, avg win ₹{(sum(wins) / len(wins)) if wins else 0:,.0f}, "
                     f"avg loss ₹{(sum(losses) / len(losses)) if losses else 0:,.0f}, "
                     f"expectancy ₹{total / len(trades):,.0f}/trade, LLM ${sum(r.llm_cost for r in reports):.4f}")
        by_sym: dict[str, list[float]] = {}
        for t in trades:
            by_sym.setdefault(t["underlying"] or t["symbol"], []).append(t["net_pnl"] or 0)
        lines.append("By instrument: " + ", ".join(f"{k} {len(v)} trades ₹{sum(v):,.0f}" for k, v in sorted(by_sym.items())))
    return "\n".join(lines)

if __name__ == "__main__":
    main()
