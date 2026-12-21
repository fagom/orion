"""Replay the live post-results desk's signal code (orion.swing.signals) day by day over the bhavcopy history and
price its trades at real NSE prices: entry at the next session's open, exit at the close `hold` sessions later.

    uv run python research/bhav/replay_live.py
"""
import math, os, sys
import numpy as np, pandas as pd
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))
from orion.swing.bhav import BhavStore
from orion.swing.signals import find_signals

ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
HOLD, HS = 5, 0.0075


def tstat(x):
    x = np.asarray(x, float)
    return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else 0.0


def main():
    st = BhavStore(ROOT + "bhav", pause_s=0)
    days = st.days()
    hist, sigs = [], []
    for i, d in enumerate(days):
        hist.append(st.atm(d, 18)); hist = hist[-250:]
        if i < 80:
            continue
        for s in find_signals(hist, liquidity_top=int(os.environ.get("TOP", 100)),
                              min_abs_z=float(os.environ.get("Z", 1.0))):
            sigs.append(dict(day=d, sym=s.symbol, side=s.side, exp=s.expiry, strike=s.strike, ref=s.ref_price,
                             z=s.z, rank=s.liq_rank, lot=s.lot))
        if i % 100 == 0:
            print(d, len(sigs), flush=True)
    sg = pd.DataFrame(sigs)
    pos = {d: i for i, d in enumerate(days)}
    rows = []
    cache = {}
    def day(d):
        if d not in cache:
            x = st.load(d); x = x[x.inst == "OPT"]
            x["px"] = np.where(x.vol > 0, x.close, x.settle)
            cache[d] = x.set_index(["sym", "expiry", "strike", "cp"])[["open", "px", "vol"]]
        return cache[d]
    for r in sg.itertuples():
        ke = pos[r.day] + 1; kx = ke + HOLD - 1
        if kx >= len(days):
            continue
        key = (r.sym, r.exp, r.strike, r.side)
        a, b = day(days[ke]), day(days[kx])
        if key not in a.index or key not in b.index:
            rows.append(dict(**r._asdict(), status="no contract")); continue
        o, v = a.loc[key, "open"], a.loc[key, "vol"]
        if not (v > 0 and o >= 2 and 0.5 <= o / r.ref <= 2):
            rows.append(dict(**r._asdict(), status="entry filter")); continue
        p1 = b.loc[key, "px"]
        buy, sell = o * (1 + HS), p1 * (1 - HS)
        ch = 0.0015 * buy + 0.001 * sell + 0.0003503 * (buy + sell) * 1.18 + 0.00003 * buy
        rows.append(dict(**r._asdict(), status="traded", entry=o, exit=p1, gross=p1 / o - 1, ret=(sell - buy - ch) / buy))
    t = pd.DataFrame(rows)
    t.to_parquet(ROOT + "bhav_replay_live.parquet")
    tr = t[t.status == "traded"].copy()
    tr["year"] = pd.to_datetime(tr.day).dt.year
    tr["q"] = pd.to_datetime(tr.day).dt.to_period("Q")
    print(t.status.value_counts().to_dict())
    print(f"traded n={len(tr)} net {tr.ret.mean()*100:.1f}% median {tr.ret.median()*100:.1f}% "
          f"win {(tr.ret>0).mean()*100:.0f}% t {tstat(tr.ret):.2f} quarter-t {tstat(tr.groupby('q').ret.mean()):.2f}")
    print(tr.groupby("year").ret.agg(["count", "mean", "median"]).round(3).to_string())
    print(tr.groupby("side").ret.agg(["count", "mean"]).round(3).to_string())
    for f in (0.01, 0.02, 0.05):
        cut = tr.ret.quantile(1 - f)
        print(f"drop top {f:.0%}: {tr[tr.ret < cut].ret.mean()*100:.1f}%")


if __name__ == "__main__":
    main()
