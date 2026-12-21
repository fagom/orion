"""Robustness of the expiry-day breakout: lookback, bar size, entry window and exit variants; ₹ account path (1 lot)."""
import numpy as np, pandas as pd
import intraday as I
from panel import day_frames, ROOT

EXITS = {"chart_stop": dict(stop=0.60, tgt=None, chart=True), "chart_stop_nofloor": dict(stop=0.99, tgt=None, chart=True),
         "hold_to_close": dict(stop=0.99, tgt=None), "chart_tgt300": dict(stop=0.60, tgt=3.0, chart=True)}

def sigs(spot, tf, n, last_entry):
    t0 = spot.index[0].normalize(); T = lambda h, m: t0 + pd.Timedelta(hours=h, minutes=m)
    b = spot.resample(f"{tf}min", label="right", closed="right", origin=T(9, 15)).agg(["max", "min", "last"]).dropna()
    b.columns = ["h", "l", "c"]
    out = []
    for i in range(n, len(b)):
        t = b.index[i]
        if not (T(10, 15) <= t <= last_entry(T)) or len(out) >= 2: continue
        hh, ll = b.h.iloc[i - n:i].max(), b.l.iloc[i - n:i].min()
        if b.c.iloc[i] > hh: out.append((t, "CE", ll))
        elif b.c.iloc[i] < ll: out.append((t, "PE", hh))
    return out

def main():
    expiries = set(pd.to_datetime(pd.read_parquet(ROOT + "bhav_nifty_opt.parquet", columns=["expiry"]).expiry.unique()).date)
    variants = [(tf, n, lw) for tf in (10, 15, 30) for n in ((4, 6, 9) if tf == 10 else (4, 6, 8) if tf == 15 else (2, 3, 4)) for lw in ("14:15", "12:30")]
    rows = []
    for d, spot, bars in day_frames():
        if d not in expiries or len(spot) < 300: continue
        end_t = spot.index[0].normalize() + pd.Timedelta(hours=15, minutes=25)
        for tf, n, lw in variants:
            h, m = map(int, lw.split(":"))
            for t, side, inval in sigs(spot, tf, n, lambda T: T(h, m)):
                te = t + pd.Timedelta(minutes=1)
                if te not in spot.index: continue
                opt = I.contract(bars, spot.loc[te], side, te)
                if opt is None: continue
                e = opt[opt.index >= te].open.iloc[0] if len(opt[opt.index >= te]) else np.nan
                for en, ex in EXITS.items():
                    r = I.simulate(opt, spot, te, side, ex, end_t, inval)
                    if r is not None:
                        rows.append(dict(date=d, tf=tf, n=n, last_entry=lw, exit=en, ret=r, prem=e))
    t = pd.DataFrame(rows); t["y"] = pd.to_datetime(t.date).dt.year
    t.to_parquet(ROOT + "oa_expiry_breakout.parquet")
    out = []
    for (tf, n, lw, en), g in t.groupby(["tf", "n", "last_entry", "exit"]):
        out.append(dict(tf=tf, n=n, last_entry=lw, exit=en, trades=len(g), net=round(g.ret.mean() * 100, 1), t=round(I.tstat(g.ret), 2),
                        trim2=round(g[g.ret < g.ret.quantile(0.98)].ret.mean() * 100, 1),
                        **{f"y{y}": round(v.ret.mean() * 100) for y, v in g.groupby("y")}))
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 300)
    r = pd.DataFrame(out); print(r.to_string(index=False))
    print(f"\nvariants positive: {(r.net > 0).mean():.0%}; all-years-positive: {(r[[c for c in r.columns if c.startswith('y')]] > 0).all(axis=1).mean():.0%}")
    # ₹ path, original spec (15m, n 6, entries to 14:15, chart_stop), 1 lot of 75
    g = t[(t.tf == 15) & (t.n == 6) & (t.last_entry == "14:15") & (t.exit == "chart_stop")].sort_values("date").copy()
    g["pnl"] = g.ret * (g.prem + I.hs(1)) * 75
    eq = g.pnl.cumsum(); dd = (eq - eq.cummax()).min()
    streak = (g.ret < 0).astype(int).groupby((g.ret >= 0).cumsum()).sum().max()
    print(f"\n1 lot, original spec: trades {len(g)}, total ₹{g.pnl.sum():,.0f}, avg ₹{g.pnl.mean():,.0f}/trade, avg premium ₹{(g.prem*75).mean():,.0f}/lot,"
          f" worst drawdown ₹{dd:,.0f}, longest losing streak {streak}")
    print(g.groupby(g.y).pnl.agg(["count", "sum"]).round(0).to_string())

if __name__ == "__main__":
    main()
