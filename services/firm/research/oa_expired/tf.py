"""Intraday NIFTY option buying on real minute prices: the same setups on 5-minute and 15-minute charts.
Signals from 5m / 15m bars of spot; exits checked on 1-minute option bars; random-entry control.
    uv run python tf.py          (HOLDOUT=1 adds 2026)
"""
import os
import numpy as np, pandas as pd
import intraday as I
from panel import day_frames, ROOT

EXITS = dict(I.EXITS, stop40_tgt150=dict(stop=0.40, tgt=1.50))

def signals_tf(spot, tf):
    s = spot; t0 = s.index[0].normalize()
    T = lambda h, m: t0 + pd.Timedelta(hours=h, minutes=m)
    b = s.resample(f"{tf}min", label="right", closed="right", origin=T(9, 15)).agg(["first", "max", "min", "last"]).dropna()
    b.columns = ["o", "h", "l", "c"]
    lo_t, hi_t = (T(10, 0), T(14, 30)) if tf == 5 else (T(10, 15), T(14, 15))
    out = []
    ema = b.c.ewm(span=20 if tf == 5 else 10, adjust=False).mean()
    counts = {}
    def add(name, t, side, inval):
        if counts.get(name, 0) < 2:
            out.append((f"{name}_{tf}m", t, side, inval)); counts[name] = counts.get(name, 0) + 1
    r = b.c.pct_change()
    for i in range(4, len(b)):
        t = b.index[i]
        if not (lo_t <= t <= hi_t): continue
        up = b.c.iloc[i] > ema.iloc[i] and ema.iloc[i] > ema.iloc[i - 3] and (b.l.iloc[i - 3:i] <= ema.iloc[i - 3:i]).any() and b.c.iloc[i] > b.h.iloc[i - 1]
        dn = b.c.iloc[i] < ema.iloc[i] and ema.iloc[i] < ema.iloc[i - 3] and (b.h.iloc[i - 3:i] >= ema.iloc[i - 3:i]).any() and b.c.iloc[i] < b.l.iloc[i - 1]
        if up or dn:
            add("EMA_pullback", t, "CE" if up else "PE", b.l.iloc[i - 3:i + 1].min() if up else b.h.iloc[i - 3:i + 1].max())
        sd = r.iloc[1:i].std()
        if i >= 6 and sd > 0 and abs(r.iloc[i]) > 2.5 * sd:
            add("momentum", t, "CE" if r.iloc[i] > 0 else "PE", b.o.iloc[i])
        n = 12 if tf == 5 else 6
        if i >= n:
            hh, ll = b.h.iloc[i - n:i].max(), b.l.iloc[i - n:i].min()
            if b.c.iloc[i] > hh: add("breakout", t, "CE", ll)
            elif b.c.iloc[i] < ll: add("breakout", t, "PE", hh)
    return out

def main():
    years = {2022, 2023, 2024, 2025} | ({2026} if os.environ.get("HOLDOUT") else set())
    expiries = set(pd.to_datetime(pd.read_parquet(ROOT + "bhav_nifty_opt.parquet", columns=["expiry"]).expiry.unique()).date)
    rows = []
    for d, spot, bars in day_frames():
        if d.year not in years or len(spot) < 300: continue
        is_exp = d in expiries
        t0 = spot.index[0].normalize(); end_t = t0 + pd.Timedelta(hours=15, minutes=25 if is_exp else 15)
        for tf in (5, 15):
            for strat, t, side, inval in signals_tf(spot, tf):
                te = t + pd.Timedelta(minutes=1)
                lo_t, hi_t = t0 + pd.Timedelta(minutes=45), t0 + pd.Timedelta(hours=14, minutes=30)
                tr = lo_t + pd.Timedelta(minutes=int(I.RNG.integers(0, int((hi_t - lo_t).total_seconds() // 60))))
                sr = "CE" if I.RNG.random() < 0.5 else "PE"
                for kind, tt, sd in (("signal", te, side), ("random", tr, sr)):
                    if tt not in spot.index: continue
                    opt = I.contract(bars, spot.loc[tt], sd, tt)
                    if opt is None: continue
                    for en, ex in EXITS.items():
                        inv = inval if kind == "signal" else spot.loc[tt] * (0.997 if sd == "CE" else 1.003)
                        rr = I.simulate(opt, spot, tt, sd, ex, end_t, inv)
                        if rr is not None:
                            rows.append(dict(date=d, expiry=is_exp, strat=strat, exit=en, kind=kind, ret=rr))
    t = pd.DataFrame(rows); t.to_parquet(ROOT + "oa_tf_trades.parquet")
    out = []
    for (strat, ex, e), g in t.groupby(["strat", "exit", "expiry"]):
        s, r = g[g.kind == "signal"], g[g.kind == "random"]
        if len(s) < 20: continue
        out.append(dict(strat=strat, exit=ex, day="expiry" if e else "normal", n=len(s), net=round(s.ret.mean() * 100, 1),
                        med=round(s.ret.median() * 100), win=round((s.ret > 0).mean() * 100), t=round(I.tstat(s.ret), 2),
                        random=round(r.ret.mean() * 100, 1), edge=round((s.ret.mean() - r.ret.mean()) * 100, 1),
                        **{f"y{y}": round(v.ret.mean() * 100, 1) for y, v in s.groupby(pd.to_datetime(s.date).dt.year)}))
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 200)
    print(pd.DataFrame(out).sort_values("t", ascending=False).to_string(index=False))
    print(f"\ntests {len(out)}")

if __name__ == "__main__":
    main()
