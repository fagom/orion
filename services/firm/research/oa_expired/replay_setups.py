"""Each of Orion's setups through the production desk engine on real minute data.

    uv run python research/oa_expired/replay_setups.py --desk index-options --und NIFTY --setup orb --from 2022-01-01
    uv run python research/oa_expired/replay_setups.py --desk stock-options --und RELIANCE --setup fvg --from 2024-01-01

Same harness as prod_replay.py (Orion's IntradayEngine, production config, deterministic review, fixed-offset ATM
pick because past option chains are not available), with the desk's setups replaced by --setup (or "all").
Index: weekly options (next week on expiry day). Stocks: monthly options, data folder {UND}_MONTH1; sessions in the
desk's last option_min_days_to_expiry days before expiry are skipped (next-month prices were not downloaded).
Writes .orion/setups/{desk}_{und}_{setup}.parquet.
"""
from __future__ import annotations

import argparse, glob, os, sys
from datetime import date, datetime, time, timedelta

import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))
import prod_replay as P
from orion.backtest.replay import run_session
from orion.config.schema import SETUP_KINDS
from orion.data.candles import IST, resample
from orion.firm.instruments import DEFAULT_DELTA, OptionContract, option_type_for, pick_expiry
from orion.firm.market import ReplayMarket

ROOT = P.ROOT


def expiries(sym: str) -> list[date]:
    out = set()
    for f in glob.glob(ROOT + "bhav/*.parquet"):
        x = pd.read_parquet(f, columns=["sym", "inst", "expiry"])
        out |= set(x[(x.sym == sym) & (x.inst == "OPT")].expiry.unique())
    return sorted(out)


class Picker(P.RealPicker):
    def __init__(self, und, exps, near, nxt, lots):
        super().__init__(exps, near, nxt, 0)
        self.und, self.lots = und, lots

    def lot_on(self, d: date) -> float:
        return float(self.lots(d))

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
        return OptionContract(f"{self.und}|{exp}|{k:g}|{otype}", "NFO", self.und, exp, k, otype, self.lot_on(now.date()),
                              DEFAULT_DELTA["ATM"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--desk", required=True)
    ap.add_argument("--und", required=True)
    ap.add_argument("--setup", required=True, help="a setup key, or 'all'")
    ap.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2022, 1, 3))
    ap.add_argument("--to", dest="end", type=date.fromisoformat, default=date(2026, 12, 18))
    ap.add_argument("--spread", type=float, default=None)
    ap.add_argument("--param", action="append", default=[], help="setup override, e.g. max_range_atr=8")
    ap.add_argument("--tag", default="")
    a = ap.parse_args()

    snap = P.prod_snapshot(a.spread)
    setups = list(SETUP_KINDS) if a.setup == "all" else [a.setup]
    desk = snap.desks[a.desk].model_copy(update={"watchlist": [a.und], "setups": setups})
    snap.desks[a.desk] = desk
    for s in setups:  # a setup switched off in config would never fire
        cfg = snap.setups[s]
        if hasattr(cfg, "enabled") and not cfg.enabled:
            snap.setups[s] = cfg = cfg.model_copy(update={"enabled": True})
        upd = {k: type(getattr(cfg, k))(v) for k, v in (x.split("=") for x in a.param) if hasattr(cfg, k)}
        if upd:
            snap.setups[s] = cfg.model_copy(update=upd)

    idx = pd.read_parquet(ROOT + f"idx1m_{a.und}.parquet")
    tf = {iv: resample(idx, iv) for iv in {desk.timeframe, desk.htf_timeframe}}
    exps = expiries(a.und)
    if a.desk == "index-options":
        near, nxt = P.option_frames(f"{a.und}_WEEK1"), P.option_frames(f"{a.und}_WEEK2")
        lots = lambda d: snap.contracts[a.und].multiplier  # noqa: E731
    else:
        near, nxt = P.option_frames(f"{a.und}_MONTH1"), {}
        lt = pd.read_parquet(ROOT + "bhav_lots.parquet")
        lt = lt[lt.sym == a.und].set_index("month").lot
        lots = lambda d: lt.get(d.strftime("%Y-%m"), lt.iloc[-1])  # noqa: E731
    picker = Picker(a.und, exps, near, nxt, lots)

    rows = []
    days = sorted(d for d in near if a.start <= d <= a.end)
    for day in days:
        nearest = min((e for e in exps if e >= day), default=None)
        if a.desk != "index-options" and nearest and (nearest - day).days < desk.option_min_days_to_expiry:
            continue  # the desk would buy next month here; not downloaded
        lo = pd.Timestamp(datetime.combine(day - timedelta(days=40), time(0)), tz=IST)
        hi = pd.Timestamp(datetime.combine(day + timedelta(days=1), time(0)), tz=IST)
        bars = {(a.und, iv): df[(df.index >= lo) & (df.index < hi)] for iv, df in tf.items()}
        bars[(a.und, "1m")] = idx[(idx.index >= lo) & (idx.index < hi)]
        if not (bars[(a.und, "1m")].index.date == day).any():
            continue
        market = ReplayMarket(bars, "1m", loader=picker.loader(day))
        try:
            rep, ledger = run_session(snap, a.desk, day, market, None, None, picker)
        except Exception as e:  # one bad session must not sink a 5-year run
            print(day, "session error:", str(e)[:150], flush=True)
            continue
        for t in rep.trades:
            dec = ledger.decisions.get(t.get("decision_id")) or {}
            rows.append({k: t.get(k) for k in ("opened_at", "closed_at", "symbol", "side", "qty", "entry_price",
                                                "exit_price", "gross_pnl", "charges", "net_pnl", "exit_reason",
                                                "multiplier")} | {"date": day, "setup": dec.get("setup")})
    os.makedirs(ROOT + "setups", exist_ok=True)
    out = pd.DataFrame(rows)
    out.to_parquet(ROOT + f"setups/{a.desk}_{a.und}_{a.setup}{a.tag}_{a.start}.parquet")
    n = out.net_pnl.sum() if len(out) else 0
    print(f"{a.desk} {a.und} {a.setup}{a.tag}: {len(out)} trades, net ₹{n:,.0f}", flush=True)


if __name__ == "__main__":
    main()
