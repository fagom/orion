"""Popular option-buyer rules on REAL option prices (bhavcopy dataset), dev years 2024-2025 by default.

    uv run python research/bhav/rules.py            # HOLDOUT=1 adds 2026

Each rule gives, per (day, underlying), +1 (buy the ATM CE next morning), -1 (buy the PE) or 0. One open
position per underlying per hold. Reports net % of premium per trade, win rate, t on the daily mean.
"""
import math, os
import numpy as np, pandas as pd
from train import features, no_overlap, tstat, HOLDS, ROOT

def rules(d):
    s = lambda b: b.astype(int)
    return {
        # futures long/short build-up (price and open interest rising together)
        "buildup": s((d.r1 > 1) & (d.f_oi_chg > 0.03)) - s((d.r1 < -1) & (d.f_oi_chg > 0.03)),
        # cheap options + breakout: IV in the bottom fifth of its 60-day range and a 1-sigma day
        "cheap_breakout": s((d.iv_rank < 0.2) & (d.r1 > 1)) - s((d.iv_rank < 0.2) & (d.r1 < -1)),
        # trend: above the 20-day average with 5-day momentum
        "trend": s((d.d_sma20 > 1) & (d.r5 > 0.5)) - s((d.d_sma20 < -1) & (d.r5 < -0.5)),
        # put writers adding (PE OI up much more than CE OI) = support -> calls; and vice versa
        "writers": s(d.doi_bal > 0.05) - s(d.doi_bal < -0.05),
        # contrarian put/call ratio extremes (per-underlying 60-day z-score)
        "pcr_fade": s(d.pcr_z < -2) - s(d.pcr_z > 2),
        # option volume spike in the day's direction
        "vol_spike": s((d.vol_spike > 2.5) & (d.r1 > 0.5)) - s((d.vol_spike > 2.5) & (d.r1 < -0.5)),
        # IV below realised vol (options cheap vs recent movement), trade the 5-day direction
        "iv_below_rv": s((d.iv_rv < 0.9) & (d.r5 > 0)) - s((d.iv_rv < 0.9) & (d.r5 < 0)),
        # 20-day breakout of the underlying
        "breakout20": s(d.r20 > 1.5) - s(d.r20 < -1.5),
    }

def main():
    ds = pd.read_parquet(ROOT + "bhav_ds_raw.parquet")
    liq = (ds.vol_CE + ds.vol_PE).groupby(ds.sym).median().sort_values(ascending=False)
    ds = features(ds[ds.sym.isin(liq.index[:120])])
    ds["pcr_z"] = ds.groupby(["kind", "sym"]).pcr.transform(lambda x: (x - x.rolling(60).mean()) / x.rolling(60).std())
    years = [2024, 2025] + ([2026] if os.environ.get("HOLDOUT") else [])
    ds = ds[ds.date.dt.year.isin(years)]
    out = []
    for H, kind in HOLDS.items():
        d = ds[ds.kind == kind].copy()
        for name, sig in rules(d).items():
            d["sig"] = sig.values
            d["ret"] = np.where(d.sig > 0, d[f"y_c_{H}"], d[f"y_p_{H}"])
            t = d[(d.sig != 0) & d.ret.notna()]
            t = no_overlap(t, H)
            for kd, sub in (("index", t[t.idx]), ("stock", t[~t.idx])):
                if len(sub) < 20: continue
                yrs = {int(y): round(g.ret.mean() * 100, 1) for y, g in sub.groupby(sub.date.dt.year)}
                out.append(dict(rule=name, hold=f"{H}d", kind=kd, n=len(sub), avg_pct=round(sub.ret.mean() * 100, 2),
                                win=round((sub.ret > 0).mean() * 100), t=round(tstat(sub.groupby("date").ret.mean()), 2),
                                **{f"y{k}": v for k, v in yrs.items()}))
        b = ds[ds.kind == kind]
        for kd, sub in (("index", b[b.idx]), ("stock", b[~b.idx])):
            out.append(dict(rule="(blind, avg CE+PE)", hold=f"{H}d", kind=kd, n=len(sub),
                            avg_pct=round(((sub[f"y_c_{H}"] + sub[f"y_p_{H}"]) / 2).mean() * 100, 2)))
    r = pd.DataFrame(out)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 200)
    print(r.sort_values("t", ascending=False, na_position="last").to_string(index=False))
    r.to_csv(ROOT + "bhav_rules.csv", index=False)

if __name__ == "__main__":
    main()
