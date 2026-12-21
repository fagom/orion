"""The expiry breakout rule on any underlying, by day type (expiry day / day before / other days).
    uv run python exp_rule.py NIFTY_WEEK1 [MORE_FOLDERS...] --expiries NIFTY --spread 0.0015
Rule (fixed from the NIFTY study, not re-tuned): 15m bars, close beyond the prior 6 bars' high/low, 10:15-14:15, max 2
per day, buy the ATM nearest-expiry option at the next minute's open, exit when spot crosses back through the other
side of that range (or -60% premium), else at 15:25 on expiry day / 15:15 otherwise. Neighbours: 10m/9 bars, 30m/3-4 bars.
"""
import argparse, glob, os
import numpy as np, pandas as pd
import intraday as I
import panel
from expiry_breakout import sigs

VARIANTS = [(15, 6), (10, 9), (30, 3), (30, 4)]
EX = dict(stop=0.60, tgt=None, chart=True)

def expiry_days(sym):
    R = panel.ROOT
    out = set()
    for f in glob.glob(R + "bhav/*.parquet"):
        x = pd.read_parquet(f, columns=["sym", "inst", "expiry"])
        out |= set(x[(x.sym == sym) & (x.inst == "OPT")].expiry.unique())
    return out

def run(folders, expiries, spread, label):
    I.hs = lambda px: max(spread * px, 0.05)
    allx = []
    for name in folders:
        for d, spot, bars in panel.day_frames(name):
            allx.append((d, spot, bars))
    days = sorted({d for d, _, _ in allx})
    nxt = {d: days[i + 1] for i, d in enumerate(days[:-1])}
    rows = []
    for d, spot, bars in allx:
        if len(spot) < 250: continue
        kind = "expiry" if d in expiries else ("day_before" if nxt.get(d) in expiries and nxt.get(d) == min((e for e in expiries if e > d), default=None) else "other")
        end_t = spot.index[0].normalize() + pd.Timedelta(hours=15, minutes=25 if kind == "expiry" else 15)
        for tf, n in VARIANTS:
            for t, side, inval in sigs(spot, tf, n, lambda T: T(14, 15)):
                te = t + pd.Timedelta(minutes=1)
                if te not in spot.index: continue
                opt = I.contract(bars, spot.loc[te], side, te)
                if opt is None: continue
                r = I.simulate(opt, spot, te, side, EX, end_t, inval)
                if r is not None:
                    rows.append(dict(und=label, date=d, kind=kind, var=f"{tf}m/{n}", ret=r))
    return pd.DataFrame(rows)

def report(t):
    t = t.copy(); t["y"] = pd.to_datetime(t.date).dt.year
    out = []
    for (u, k, v), g in t.groupby(["und", "kind", "var"]):
        out.append(dict(und=u, day=k, rule=v, n=len(g), net=round(g.ret.mean() * 100, 1), med=round(g.ret.median() * 100),
                        win=round((g.ret > 0).mean() * 100), t=round(I.tstat(g.ret), 2),
                        trim2=round(g[g.ret < g.ret.quantile(0.98)].ret.mean() * 100, 1),
                        **{f"y{y}": round(x.ret.mean() * 100) for y, x in g.groupby("y")}))
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 300)
    print(pd.DataFrame(out).to_string(index=False))

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folders", nargs="+"); ap.add_argument("--expiries"); ap.add_argument("--spread", type=float, default=0.0015)
    ap.add_argument("--label")
    a = ap.parse_args()
    t = run(a.folders, expiry_days(a.expiries), a.spread, a.label or a.expiries)
    t.to_parquet(panel.ROOT + f"oa_exprule_{a.label or a.expiries}.parquet")
    report(t)
