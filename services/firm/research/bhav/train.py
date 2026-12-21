"""Walk-forward option-buying model on REAL option prices (NSE bhavcopies).

    uv run --with lightgbm python research/bhav/train.py

Features from day t's close: underlying momentum/trend/realised vol, real ATM IV and its changes/rank, CE/PE
open-interest build-up, put/call ratios, option volume, futures OI build-up, NIFTY's state, calendar.
Per hold H: regress the CE and the PE net return; trade the better side when it clears the top-q threshold
of the TRAINING predictions; one open position per underlying per hold. Test years 2024, 2025;
2026 is a sealed holdout, scored only with HOLDOUT=1.
"""
import math, os, sys
import numpy as np, pandas as pd, lightgbm as lgb

ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
HOLDS = {1: "h1", 3: "h3", 5: "h5", 10: "h10"}
QS = (0.10, 0.03, 0.01)
P = dict(objective="huber", alpha=0.3, learning_rate=0.03, num_leaves=31, min_data_in_leaf=300,
         feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1, lambda_l2=5.0, verbose=-1, seed=7)

def tstat(x):
    x = np.asarray(x, float); return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else 0.0

def features(ds):
    ds = ds.sort_values(["kind", "sym", "date"]).copy()
    g = ds.groupby(["kind", "sym"], sort=False)
    lf = np.log(ds.F)
    for n in (1, 3, 5, 10, 20):
        ds[f"r{n}"] = lf - g.F.transform(lambda s: np.log(s).shift(n))
    ret1 = ds.r1
    ds["rv10"] = ret1.groupby([ds.kind, ds.sym]).transform(lambda s: s.rolling(10).std() * math.sqrt(252))
    ds["rv20"] = ret1.groupby([ds.kind, ds.sym]).transform(lambda s: s.rolling(20).std() * math.sqrt(252))
    for n in (1, 3, 5, 10, 20):
        ds[f"r{n}"] = ds[f"r{n}"] / (ds.rv20 / math.sqrt(252) * math.sqrt(n))     # in sigmas
    ds["d_sma20"] = (ds.F / g.F.transform(lambda s: s.rolling(20).mean()) - 1) / (ds.rv20 / math.sqrt(252))
    ds["d_sma50"] = (ds.F / g.F.transform(lambda s: s.rolling(50).mean()) - 1) / (ds.rv20 / math.sqrt(252))
    ds["iv_rv"] = ds.iv / ds.rv20
    ds["iv_chg1"] = ds.iv - g.iv.shift(1)
    ds["iv_chg5"] = ds.iv - g.iv.shift(5)
    ds["iv_rank"] = g.iv.transform(lambda s: s.rolling(60, min_periods=20).rank(pct=True))
    ds["pcr"] = ds.oi_PE / ds.oi_CE
    ds["pcr_chg"] = ds.pcr - g.pcr.shift(1)
    ds["doi_bal"] = (ds.doi_PE - ds.doi_CE) / (ds.oi_PE + ds.oi_CE)
    ds["vol_pc"] = ds.vol_PE / ds.vol_CE
    tv = ds.vol_PE + ds.vol_CE
    ds["vol_spike"] = tv / tv.groupby([ds.kind, ds.sym]).transform(lambda s: s.rolling(20).mean().shift())
    ds["f_oi_chg"] = ds.f_doi / ds.f_oi
    ds["buildup"] = np.sign(ds.r1) * ds.f_oi_chg
    ds["cp_skew"] = (ds.ce - ds.pe) / (ds.ce + ds.pe) - (ds.F - ds.strike) / ds.F * 10
    ds["dte"] = ds["T"] * 365
    ds["dow"] = ds.date.dt.weekday
    ds["is_index"] = ds.idx.astype(int)
    mk = ds[ds.sym == "NIFTY"][["date", "kind", "iv", "iv_chg1", "r1", "r5", "pcr", "iv_rank"]]
    mk.columns = ["date", "kind"] + [f"n_{c}" for c in mk.columns[2:]]
    return ds.merge(mk, on=["date", "kind"], how="left")

FEATS = ["r1", "r3", "r5", "r10", "r20", "rv10", "rv20", "d_sma20", "d_sma50", "iv", "iv_rv", "iv_chg1", "iv_chg5",
         "iv_rank", "pcr", "pcr_chg", "doi_bal", "vol_pc", "vol_spike", "f_oi_chg", "buildup", "cp_skew", "dte",
         "dow", "is_index", "n_iv", "n_iv_chg1", "n_r1", "n_r5", "n_pcr", "n_iv_rank"]

def no_overlap(k, H):
    k = k.sort_values(["sym", "date"]); keep, last = [], {}
    for i, r in zip(k.index, k.itertuples()):
        if r.k >= last.get(r.sym, -10**9) + H:
            keep.append(i); last[r.sym] = r.k
    return k.loc[keep]

def main():
    ds = pd.read_parquet(ROOT + "bhav_ds_raw.parquet")
    # liquid underlyings only: median ATM option volume (CE+PE) in the top 120
    liq = (ds.vol_CE + ds.vol_PE).groupby(ds.sym).median().sort_values(ascending=False)
    ds = ds[ds.sym.isin(liq.index[:120])]
    ds = features(ds)
    ds["yr"] = ds.date.dt.year
    out, imp = [], pd.Series(0.0, index=FEATS)
    for H, kind in HOLDS.items():
        yc, yp = f"y_c_{H}", f"y_p_{H}"
        data = ds[(ds.kind == kind)].dropna(subset=[yc, yp])
        for Y in [y for y in (2024, 2025, 2026) if y < 2026 or os.environ.get('HOLDOUT')]:
            tr = data[data.date < pd.Timestamp(Y, 1, 1) - pd.Timedelta(days=21)]
            te = data[data.yr == Y].copy()
            if len(tr) < 5000 or te.empty: continue
            ptr = {}
            for tag, y in (("c", yc), ("p", yp)):
                m = lgb.train(P, lgb.Dataset(tr[FEATS], tr[y].clip(-1, 3)), num_boost_round=400)
                te[f"pr_{tag}"] = m.predict(te[FEATS]); ptr[tag] = m.predict(tr[FEATS])
                imp += pd.Series(m.feature_importance("gain"), index=FEATS)
            best = np.maximum(ptr["c"], ptr["p"])
            te["side"] = np.where(te.pr_c >= te.pr_p, "c", "p"); te["pred"] = te[["pr_c", "pr_p"]].max(axis=1)
            te["ret"] = np.where(te.side == "c", te[yc], te[yp])
            for q in QS:   # q now = top-k per day per group (index / stock), predicted return > 0
                for kd, grp in (("index", te[te.idx]), ("stock", te[~te.idx])):
                    k_ = {0.10: 5, 0.03: 2, 0.01: 1}[q] if kd == "stock" else {0.10: 2, 0.03: 1, 0.01: 1}[q]
                    cand = grp[grp.pred > 0].sort_values("pred", ascending=False).groupby("date").head(k_)
                    sub = no_overlap(cand, H)
                    out.append(dict(H=H, q=f"top{k_}", kind=kd, yr=Y, n=len(sub), s=sub.ret.sum(), w=(sub.ret > 0).sum(),
                                    daily=sub.groupby("date").ret.mean().tolist(), calls=(sub.side == "c").sum()))
            for kd, sub in (("index", te[te.idx]), ("stock", te[~te.idx])):
                out.append(dict(H=H, q="blind", kind=kd, yr=Y, n=len(sub), s=((sub[yc] + sub[yp]) / 2).sum(), w=0,
                                daily=[], calls=0))
        print("H", H, "done", flush=True)
    o = pd.DataFrame(out); rows = []
    for (H, q, kd), g in o.groupby(["H", "q", "kind"], sort=False):
        n = g.n.sum(); daily = sum(g.daily, [])
        rows.append(dict(hold=f"{H}d", q=q, kind=kd, trades=n, avg_pct=round(g.s.sum() / max(n, 1) * 100, 2),
                         win=round(g.w.sum() / max(n, 1) * 100), calls=round(g.calls.sum() / max(n, 1) * 100),
                         t_daily=round(tstat(daily), 2) if daily else None,
                         **{f"y{int(r.yr)}": (round(r.s / r.n * 100, 1) if r.n else None) for r in g.itertuples()}))
    r = pd.DataFrame(rows)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 100)
    print("\nOut-of-sample on real option prices, net of costs. avg = % of premium per trade.\n")
    print(r.to_string(index=False))
    print("\nTop features:", ", ".join((imp / imp.sum()).sort_values(ascending=False).head(12).round(3).index))
    r.to_csv(ROOT + "bhav_results.csv", index=False)

if __name__ == "__main__":
    main()
