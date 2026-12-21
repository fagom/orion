"""Replay Orion's production index-options desk (exact code, production config) on real minute data, 2022-2026.

    uv run python research/oa_expired/prod_replay.py [--spread 0.15] [--from 2022-01-01] [--to 2026-12-18]

- Index bars: real NIFTY 1m OHLC from OpenAlgo /history, resampled by Orion's own resampler.
- Options: real 1m prices of the NIFTY weekly strikes from OpenAlgo /expiredhistory (nearest expiry every day; the
  next expiry on expiry days, which is what the desk buys because option_min_days_to_expiry = 1).
- Config: production's live config rows (.orion/prod_config.json). Watchlist cut to NIFTY (the only index with
  every-day data). No LLM: the review step uses Orion's deterministic threshold, as in orion.backtest.replay.
"""
from __future__ import annotations

import argparse, glob, json, os, sys
from datetime import date, datetime, time, timedelta

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))
sys.path.insert(0, os.path.dirname(__file__))
from orion.backtest.replay import run_session
from orion.config.schema import SETUP_KINDS, ContractSpec, DeskConfig, AgentConfig, get_kind
from orion.config.snapshot import Snapshot
from orion.data.candles import IST, resample
from orion.firm.instruments import DEFAULT_DELTA, OptionContract, option_type_for, pick_expiry
from orion.firm.market import ReplayMarket

ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
UND = "NIFTY"


def prod_snapshot(spread: float | None) -> Snapshot:
    rows = {(x["kind"], x["key"]): x["data"] for x in json.load(open(ROOT + "prod_config.json"))}
    one = lambda k: get_kind(k).model.model_validate(rows[(k, "default")])  # noqa: E731
    paper = one("paper")
    if spread is not None:
        paper = paper.model_copy(update={"options_half_spread_pct": spread})
    desks = {k: DeskConfig.model_validate(v) for (kind, k), v in rows.items() if kind == "desk"}
    desks["index-options"] = desks["index-options"].model_copy(update={"watchlist": [UND]})
    contracts = {}
    for (kind, k), v in rows.items():
        if kind == "contract":
            s = ContractSpec.model_validate(v); contracts[s.name.upper()] = s
    agents = {k: AgentConfig.model_validate(v) for (kind, k), v in rows.items() if kind == "agent"}
    return Snapshot(firm=one("firm"), risk=one("risk"), paper=paper, scoring=one("scoring"), routines=one("routines"),
                    desks=desks, agents=agents, setups={s: one(k) for s, k in SETUP_KINDS.items()},
                    contracts=contracts, longterm=one("longterm"))


def expiries() -> list[date]:
    out = set()
    for f in glob.glob(ROOT + "bhav/*.parquet"):
        x = pd.read_parquet(f, columns=["sym", "inst", "expiry"])
        out |= set(x[(x.sym == UND) & (x.inst == "OPT")].expiry.unique())
    return sorted(out)


def option_frames(folder: str) -> dict[date, pd.DataFrame]:
    """Day -> 1m option bars (t tz-aware IST, strike, side, open/high/low/close)."""
    out: dict[date, list] = {}
    for f in glob.glob(ROOT + f"expired/{folder}/*.parquet"):
        if os.path.getsize(f) < 2000:
            continue
        x = pd.read_parquet(f, columns=["open", "high", "low", "close", "strike", "timestamp", "side"])
        x["t"] = pd.to_datetime(x.timestamp, unit="s", utc=True).dt.tz_convert(IST)
        for d, g in x.groupby(x.t.dt.date):
            out.setdefault(d, []).append(g)
    return {d: pd.concat(v).drop_duplicates(["t", "strike", "side"]).drop(columns="timestamp") for d, v in out.items()}


class RealPicker:
    """Nearest strike to spot among the strikes that traded that minute, on the expiry the desk's rule picks."""

    def __init__(self, exps, near, nxt, lot):
        self.exps, self.near, self.nxt, self.lot = exps, near, nxt, lot

    def frame(self, exp: date, today: date) -> pd.DataFrame | None:
        nearest = min(e for e in self.exps if e >= today)
        src = self.near if exp == nearest else self.nxt if exp == min(e for e in self.exps if e > nearest) else None
        return src.get(today) if src is not None else None

    def pick(self, underlying, side, spot, now, desk):
        otype = option_type_for(side)
        exp = pick_expiry([e for e in self.exps if e >= now.date()], now.date(), desk.option_min_days_to_expiry)
        f = self.frame(exp, now.date()) if exp else None
        if f is None:
            return None
        here = f[(f.side == otype) & (f.t >= now) & (f.t < now + timedelta(minutes=2))]
        if here.empty:
            return None
        k = float(min(here.strike.unique(), key=lambda s: abs(s - spot)))
        return OptionContract(f"{UND}|{exp}|{k:g}|{otype}", "NFO", UND, exp, k, otype, self.lot, DEFAULT_DELTA["ATM"])

    def loader(self, today: date):
        def load(symbol: str, interval: str) -> pd.DataFrame:
            _, exp, k, otype = symbol.split("|")
            f = self.frame(date.fromisoformat(exp), today)
            g = f[(f.strike == float(k)) & (f.side == otype)].set_index("t").sort_index()[["open", "high", "low", "close"]]
            g = g.assign(volume=0.0)
            g.index.name = "ts"
            return g if interval == "1m" else resample(g, interval)
        return load


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spread", type=float, default=None, help="options half-spread %% (default: production's)")
    ap.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2022, 1, 3))
    ap.add_argument("--to", dest="end", type=date.fromisoformat, default=date(2026, 12, 18))
    ap.add_argument("--out", default="prod_replay")
    a = ap.parse_args()
    snap = prod_snapshot(a.spread)
    desk = snap.desks["index-options"]
    idx = pd.read_parquet(ROOT + f"idx1m_{UND}.parquet")
    tf = {iv: resample(idx, iv) for iv in {desk.timeframe, desk.htf_timeframe}}
    exps = expiries()
    near, nxt = option_frames(f"{UND}_WEEK1"), option_frames(f"{UND}_WEEK2")
    picker = RealPicker(exps, near, nxt, snap.contracts[UND].multiplier)
    rows, days = [], sorted(d for d in near if a.start <= d <= a.end)
    for i, day in enumerate(days):
        lo = pd.Timestamp(datetime.combine(day - timedelta(days=40), time(0)), tz=IST)
        hi = pd.Timestamp(datetime.combine(day + timedelta(days=1), time(0)), tz=IST)
        bars = {(UND, iv): df[(df.index >= lo) & (df.index < hi)] for iv, df in tf.items()}
        bars[(UND, "1m")] = idx[(idx.index >= lo) & (idx.index < hi)]
        if not (bars[(UND, "1m")].index.date == day).any():
            continue
        market = ReplayMarket(bars, "1m", loader=picker.loader(day))
        rep, ledger = run_session(snap, "index-options", day, market, None, None, picker)
        for t in rep.trades:
            rows.append({k: t.get(k) for k in ("opened_at", "closed_at", "symbol", "side", "qty", "entry_price", "exit_price",
                                                "gross_pnl", "charges", "net_pnl", "exit_reason", "multiplier")} | {"date": day})
        if i % 100 == 0:
            n = pd.DataFrame(rows)
            print(day, len(rows), "trades", f"net ₹{n.net_pnl.sum():,.0f}" if len(n) else "", flush=True)
    t = pd.DataFrame(rows)
    t.to_parquet(ROOT + f"{a.out}.parquet")
    report(t)


def report(t: pd.DataFrame):
    t = t.copy()
    t["y"] = pd.to_datetime(t.date).dt.year
    ex = set(expiries()); t["exp_day"] = [d in ex for d in t.date]
    t["prem"] = t.entry_price * t.qty * t.multiplier
    t["ret"] = t.net_pnl / t.prem
    print(f"\n{len(t)} trades, net ₹{t.net_pnl.sum():,.0f}, win {100 * (t.net_pnl > 0).mean():.0f}%, "
          f"avg ₹{t.net_pnl.mean():,.0f}/trade, avg return {100 * t.ret.mean():.1f}% of premium")
    print((t.groupby("y").agg(trades=("net_pnl", "size"), net=("net_pnl", "sum"), avg_ret=("ret", "mean"),
                              win=("net_pnl", lambda s: (s > 0).mean()))).round(3).to_string())
    print(t.groupby("exp_day").agg(trades=("net_pnl", "size"), net=("net_pnl", "sum"), avg_ret=("ret", "mean")).round(3).to_string())
    print(t.groupby("exit_reason").agg(trades=("net_pnl", "size"), net=("net_pnl", "sum"), avg_ret=("ret", "mean")).round(3).to_string())


if __name__ == "__main__":
    main()
