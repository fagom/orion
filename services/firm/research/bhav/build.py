"""Real-price option-buying dataset from NSE bhavcopies (.orion/bhav/*.parquet).

One row per (day t, underlying). Features use day t's closing data only. Labels: buy the ATM CE / PE at
day t+1's real open, sell at the real close H sessions later (H=1: same-day open->close), net of costs.
Expiry: the nearest with at least 4, 7, 10, 18 calendar days left for H = 1, 3, 5, 10 (never expires mid-hold).

    uv run python research/bhav/build.py          # writes .orion/bhav_ds.parquet
"""
import glob, math, os
from datetime import timedelta
import numpy as np, pandas as pd

ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
HOLDS = {1: "h1", 3: "h3", 5: "h5", 10: "h10"}
MIN_DTE = {"h1": 4, "h3": 7, "h5": 10, "h10": 18}
HS = {True: 0.005, False: 0.01}          # half-spread: index / stock options
R = 0.065

def ncdf(x):
    return 0.5 * (1 + np.vectorize(math.erf)(x / math.sqrt(2)))

def b76_straddle(F, K, T, iv):
    sd = iv * np.sqrt(T); d1 = (np.log(F / K) + sd * sd / 2) / sd; d2 = d1 - sd
    c = F * ncdf(d1) - K * ncdf(d2); p = K * ncdf(-d2) - F * ncdf(-d1)
    return np.exp(-R * T) * (c + p)

def implied_vol(price, F, K, T):
    lo, hi = np.full(len(price), 0.01), np.full(len(price), 3.0)
    for _ in range(40):
        mid = (lo + hi) / 2
        v = b76_straddle(F, K, T, mid)
        lo, hi = np.where(v < price, mid, lo), np.where(v < price, hi, mid)
    out = (lo + hi) / 2
    return np.where((out > 0.011) & (out < 2.99), out, np.nan)

def net_ret(p0, p1, idx):
    hs = np.where(idx, HS[True], HS[False])
    buy = p0 * (1 + hs); sell = np.maximum(p1 * (1 - hs), 0)
    # charges per unit of premium: ₹40 brokerage is small vs a lot's premium; approximate it as 0.15% of buy
    charges = 0.0015 * buy + 0.001 * sell + 0.0003503 * (buy + sell) * 1.18 + 0.00003 * buy
    return (sell - buy - charges) / buy

def load():
    fs = sorted(glob.glob(ROOT + "bhav/*.parquet"))
    cols = ["date", "sym", "inst", "idx", "expiry", "strike", "cp", "open", "close", "settle", "oi", "doi", "vol"]
    x = pd.concat([pd.read_parquet(f, columns=cols) for f in fs], ignore_index=True)
    x["date"] = pd.to_datetime(x.date); x["expiry"] = pd.to_datetime(x.expiry)
    x["px"] = np.where(x.vol > 0, x.close, x.settle)
    return x

def main():
    x = load()
    days = np.array(sorted(x.date.unique()))
    nxt = {d: i for i, d in enumerate(days)}
    fut = x[x.inst == "FUT"].sort_values("expiry").groupby(["date", "sym"]).first()[["px", "oi", "doi", "idx"]]
    fut.columns = ["F", "f_oi", "f_doi", "idx"]
    opt = x[x.inst == "OPT"].copy()
    opt["dte"] = (opt.expiry - opt.date).dt.days
    # price lookup for labels: (date, sym, expiry, strike, cp) -> open, close-or-settle, vol
    look = opt.set_index(["date", "sym", "expiry", "strike", "cp"])[["open", "px", "vol"]].sort_index()

    rows = []
    for kind, mind in MIN_DTE.items():
        o = opt[opt.dte >= mind]
        exp = o.groupby(["date", "sym"]).expiry.min().rename("exp")
        o = o.join(exp, on=["date", "sym"]); o = o[o.expiry == o.exp].join(fut[["F"]], on=["date", "sym"])
        # chain aggregates on the chosen expiry
        agg = o.groupby(["date", "sym", "cp"]).agg(oi=("oi", "sum"), doi=("doi", "sum"), vol=("vol", "sum")).unstack("cp")
        agg.columns = [f"{a}_{b}" for a, b in agg.columns]
        # ATM: strike nearest the future with both legs present
        both = o.pivot_table(index=["date", "sym", "strike"], columns="cp", values="px", aggfunc="first").dropna()
        both = both.join(o.groupby(["date", "sym"]).agg(F=("F", "first"), exp=("exp", "first")), on=["date", "sym"])
        both["dist"] = (both.index.get_level_values("strike") / both.F - 1).abs()
        atm = both.sort_values("dist").groupby(level=["date", "sym"]).head(1).reset_index()
        atm = atm.rename(columns={"CE": "ce", "PE": "pe"})
        atm = atm.join(agg, on=["date", "sym"])
        atm["kind"] = kind
        rows.append(atm)
    ds = pd.concat(rows, ignore_index=True)
    ds["T"] = ((ds.exp - ds.date).dt.days.clip(lower=1)) / 365
    ds["iv"] = implied_vol((ds.ce + ds.pe).values, ds.F.values, ds.strike.values, ds["T"].values)
    ds = ds.join(fut[["f_oi", "f_doi", "idx"]], on=["date", "sym"])

    # labels (vectorised joins): entry = next session's open, exit = close (or settle) H sessions later
    pos = pd.Series(np.arange(len(days)), index=days)
    ds["k"] = ds.date.map(pos)
    px = opt[["date", "sym", "expiry", "strike", "cp", "open", "px", "vol"]].rename(columns={"expiry": "exp"})
    for H, kind in HOLDS.items():
        sub = ds[(ds.kind == kind) & (ds.k + H < len(days))][["date", "sym", "exp", "strike", "idx", "k"]].copy()
        sub["d1"] = days[(sub.k + 1).values]; sub["dH"] = days[(sub.k + H).values]
        for cp, tag in (("CE", "c"), ("PE", "p")):
            p_ = px[px.cp == cp]
            sub["p0"] = ds.loc[sub.index, cp.lower()].values      # day-t price of the same contract
            e = sub.merge(p_.rename(columns={"date": "d1", "open": "o1", "vol": "v1"})[["d1", "sym", "exp", "strike", "o1", "v1"]],
                          on=["d1", "sym", "exp", "strike"], how="left")
            e = e.merge(p_.rename(columns={"date": "dH", "px": "pH"})[["dH", "sym", "exp", "strike", "pH"]],
                        on=["dH", "sym", "exp", "strike"], how="left")
            ok = (e.v1 > 0) & (e.o1 > 0) & e.pH.notna() & (e.o1 / e.p0).between(0.5, 2.0) & (e.d1 < e.exp) & (e.o1 >= np.where(e.idx, 5.0, 2.0))
            e["y"] = np.where(ok, net_ret(e.o1.values, e.pH.fillna(0).values, e.idx.values.astype(bool)), np.nan)
            ds = ds.merge(e[["date", "sym", "y"]].rename(columns={"y": f"y_{tag}_{H}"}).assign(kind=kind),
                          on=["date", "sym", "kind"], how="left")
        print("labels", H, "done", flush=True)
    ds.to_parquet(ROOT + "bhav_ds_raw.parquet")
    print(len(ds), "rows")

if __name__ == "__main__":
    main()
