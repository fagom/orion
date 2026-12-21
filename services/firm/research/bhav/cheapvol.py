"""Buy options only when they are cheap: implied vol low vs realised / its own history / a volatility squeeze.

Labels from build.py (ATM, next open -> close H sessions later, never past expiry), re-costed with the REAL
half-spreads measured from Orion's chain snapshots (NIFTY 0.11%, BANKNIFTY 0.15%, stocks ~0.55%) instead of the
0.5% / 1% the labels were built with: net += 2 * (assumed - real).
Trades: straddle (both legs, non-directional) and trend-direction single leg (CE if 20-day trend up, else PE).
Benchmark: the same-day average straddle / leg return across all universe names (strips market-wide vol moves).
Dev 2022-2025; HOLDOUT=1 adds 2026.
"""
import math, os
import numpy as np, pandas as pd
ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
ADJ = {True: 2 * (0.005 - 0.0013), False: 2 * (0.01 - 0.0055)}
INDEX = {"NIFTY", "BANKNIFTY"}

def tstat(x):
    x = np.asarray(x, float); x = x[~np.isnan(x)]
    return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else 0.0

def main():
    years = [2022, 2023, 2024, 2025] + ([2026] if os.environ.get("HOLDOUT") else [])
    fut = pd.read_parquet(ROOT + "bhav_fut_cont.parquet").sort_values(["sym", "date"])
    g = fut.groupby("sym")
    fut["r"] = g.c.pct_change()
    lr = np.log(1 + fut.r)
    fut["rv5"] = lr.groupby(fut.sym).transform(lambda s: s.rolling(5).std()) * math.sqrt(252)
    fut["rv20"] = lr.groupby(fut.sym).transform(lambda s: s.rolling(20).std()) * math.sqrt(252)
    fut["rv60"] = lr.groupby(fut.sym).transform(lambda s: s.rolling(60).std()) * math.sqrt(252)
    rng = np.log(fut.h / fut.l)
    fut["pk10"] = rng.groupby(fut.sym).transform(lambda s: s.rolling(10).mean())   # range compression
    fut["pk60"] = rng.groupby(fut.sym).transform(lambda s: s.rolling(60).mean())
    fut["trend"] = np.sign(fut.c / g.c.shift(20) - 1)
    ds = pd.read_parquet(ROOT + "bhav_ds_raw.parquet", columns=["date", "sym", "kind", "idx", "iv", "ce", "pe", "vol_CE", "vol_PE",
                                                               "y_c_3", "y_p_3", "y_c_5", "y_p_5", "y_c_10", "y_p_10"])
    ds["date"] = pd.to_datetime(ds.date)
    liq = (ds[(ds.date < "2026-01-01") & ~ds.idx].pipe(lambda x: x.vol_CE + x.vol_PE)).groupby(ds.sym).median().sort_values(ascending=False)
    uni = set(liq.index[:100]) | INDEX
    out = []
    for H in (3, 5, 10):
        x = ds[(ds.kind == f"h{H}") & ds.sym.isin(uni)].merge(fut[["sym", "date", "rv5", "rv20", "rv60", "pk10", "pk60", "trend"]], on=["sym", "date"])
        x = x.sort_values(["sym", "date"])
        x["ivrank"] = x.groupby("sym").iv.transform(lambda s: s.rolling(250, min_periods=120).apply(lambda w: (w[:-1] < w[-1]).mean(), raw=True))
        isidx = x.sym.isin(INDEX)
        adj = np.where(isidx, ADJ[True], ADJ[False])
        yc, yp = x[f"y_c_{H}"] + adj, x[f"y_p_{H}"] + adj
        x["strad"] = (x.ce * (1 + yc) + x.pe * (1 + yp)) / (x.ce + x.pe) - 1
        x["dirleg"] = np.where(x.trend >= 0, yc, yp)
        x = x.dropna(subset=["strad"])
        x["grp"] = np.where(x.sym.isin(INDEX), "index", "stocks")
        for col in ("strad", "dirleg"):
            x[f"xs_{col}"] = x.groupby(["date", "grp"])[col].transform("mean")
        x = x[x.date.dt.year.isin(years)]
        rules = {
            "all (baseline)": pd.Series(True, index=x.index),
            "iv<rv20 x0.9": x.iv < 0.9 * x.rv20,
            "iv<rv20 x0.8": x.iv < 0.8 * x.rv20,
            "ivrank<20%": x.ivrank < 0.2,
            "ivrank<10%": x.ivrank < 0.1,
            "rv5>rv20 & iv<rv5": (x.rv5 > x.rv20) & (x.iv < x.rv5),
            "squeeze pk10<0.6pk60": x.pk10 < 0.6 * x.pk60,
            "squeeze & ivrank<30%": (x.pk10 < 0.7 * x.pk60) & (x.ivrank < 0.3),
            "iv<rv60 x0.8 & ivrank<30%": (x.iv < 0.8 * x.rv60) & (x.ivrank < 0.3),
        }
        for name, m in rules.items():
            for grp in ("index", "stocks"):
                s = x[m.fillna(False) & (x.grp == grp)]
                if len(s) < 30: continue
                for col in ("strad", "dirleg"):
                    ex = s[col] - s[f"xs_{col}"]
                    out.append(dict(rule=name, grp=grp, trade=col, H=H, n=len(s), days=s.date.nunique(),
                                    net=round(s[col].mean() * 100, 1), med=round(s[col].median() * 100), t=round(tstat(s.groupby("date")[col].mean()), 2),
                                    vs_all=round(ex.mean() * 100, 1), t_vs=round(tstat(ex.groupby(s.date).mean()), 2),
                                    **{f"y{y}": round(v[col].mean() * 100) for y, v in s.groupby(s.date.dt.year)}))
    r = pd.DataFrame(out)
    pd.set_option("display.width", 300); pd.set_option("display.max_rows", 400)
    print(r.sort_values(["grp", "trade", "H", "rule"]).to_string(index=False))
    print(f"\ntests {len(r)}; Bonferroni |t| > 3.3")
    print("\nbest by t:"); print(r.sort_values("t", ascending=False).head(10).to_string(index=False))

if __name__ == "__main__":
    main()
