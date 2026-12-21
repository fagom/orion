"""CE/PE premium-chart signals on REAL contract prices: breakouts of the option's own price, read with its OI.

    uv run python research/bhav/premium.py           # dev years 2022-2025; HOLDOUT=1 adds 2026

Universe: indices + the 80 most liquid stocks; contracts within 3% of the near future, 7-45 days to expiry,
traded that day. Signal on day t's close for a contract (one per underlying per side per day, nearest ATM):
  brk_oi_up   close > highest close of the prior 5 sessions, and OI up >= 10% on the day (fresh buying)
  brk_oi_dn   same breakout, OI down >= 5% (short covering)
  brk_any     breakout alone
  brk_und     breakout and the underlying future up (CE) / down (PE) >= 1% on the day
Trade: buy that contract at day t+1's open (0.5-2x day t's close, >= Rs 2 / Rs 5 index), sell at the close H
sessions later (H = 1, 3, 5). One position per underlying per signal at a time.
"""
import glob, math, os
import numpy as np, pandas as pd

ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
def tstat(x):
    x = np.asarray(x, float); return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else 0.0

def main():
    fs = sorted(glob.glob(ROOT + "bhav/*.parquet"))
    cols = ["date", "sym", "inst", "idx", "expiry", "strike", "cp", "open", "close", "settle", "oi", "vol"]
    x = pd.concat([pd.read_parquet(f, columns=cols) for f in fs], ignore_index=True)
    x["date"] = pd.to_datetime(x.date); x["expiry"] = pd.to_datetime(x.expiry)
    fut = x[x.inst == "FUT"].sort_values("expiry").groupby(["date", "sym"]).close.first().rename("F")
    o = x[x.inst == "OPT"].join(fut, on=["date", "sym"])
    vol_by = (o.vol).groupby(o.sym).sum()
    stocks = vol_by[~o.groupby("sym").idx.first()].sort_values(ascending=False).index[:80]
    o = o[o.idx | o.sym.isin(stocks)]
    days = np.array(sorted(o.date.unique())); pos = pd.Series(np.arange(len(days)), index=days)
    o["k"] = o.date.map(pos)
    o["px"] = np.where(o.vol > 0, o.close, o.settle)
    o = o.sort_values(["sym", "expiry", "strike", "cp", "k"])
    g = o.groupby(["sym", "expiry", "strike", "cp"], sort=False)
    o["hi5"] = g.px.transform(lambda s: s.shift(1).rolling(5, min_periods=5).max())
    o["lo5"] = g.px.transform(lambda s: s.shift(1).rolling(5, min_periods=5).min())
    o["oi_prev"] = g.oi.shift(1); o["k_prev"] = g.k.shift(1)
    o["F_prev"] = o.groupby("sym").F.transform(lambda s: s)  # placeholder, replaced below
    fprev = fut.groupby(level="sym").shift(1).rename("Fp")
    o = o.join(fprev, on=["date", "sym"])
    dte = (o.expiry - o.date).dt.days
    elig = (o.vol > 0) & ((o.strike / o.F - 1).abs() <= 0.03) & dte.between(7, 45) & (o.k_prev == o.k - 1)
    e = o[elig].copy()
    e["brk"] = e.px > e.hi5
    e["oi_chg"] = e.oi / e.oi_prev - 1
    e["und"] = (e.F / e.Fp - 1) * np.where(e.cp == "CE", 1, -1)
    e["dist"] = (e.strike / e.F - 1).abs()
    e["dip"] = e.px < e.lo5
    sigs = {"dip_any": e.dip, "dip_oi_dn": e.dip & (e.oi_chg <= -0.05), "dip_oi_up": e.dip & (e.oi_chg >= 0.10),
            "dip_und_against": e.dip & (e.und <= -0.01)} if os.environ.get("DIPS") else {"brk_any": e.brk, "brk_oi_up": e.brk & (e.oi_chg >= 0.10), "brk_oi_dn": e.brk & (e.oi_chg <= -0.05),
            "brk_und": e.brk & (e.und >= 0.01)}
    look = o.set_index(["sym", "expiry", "strike", "cp", "k"])[["open", "px", "vol"]]
    years = [2022, 2023, 2024, 2025] + ([2026] if os.environ.get("HOLDOUT") else [])
    out = []
    for name, m in sigs.items():
        c = e[m].sort_values("dist").groupby(["date", "sym", "cp"]).head(1)
        for H in (1, 3, 5):
            q = c[["sym", "expiry", "strike", "cp", "k", "px", "idx", "date"]].copy()
            q = q[q.k + H < len(days)]
            a = look.reindex(pd.MultiIndex.from_arrays([q.sym, q.expiry, q.strike, q.cp, q.k + 1])).reset_index(drop=True)
            z = look.reindex(pd.MultiIndex.from_arrays([q.sym, q.expiry, q.strike, q.cp, q.k + H])).reset_index(drop=True)
            q = q.reset_index(drop=True)
            q["o1"], q["v1"], q["pH"] = a.open.values, a.vol.values, z.px.values
            ok = (q.v1 > 0) & q.pH.notna() & (q.o1 / q.px).between(0.5, 2.0) & (q.o1 >= np.where(q.idx, 5.0, 2.0))
            q = q[ok]
            hs = np.where(q.idx, 0.005, 0.01)
            buy = q.o1 * (1 + hs); sell = q.pH * (1 - hs)
            ch = 0.0015 * buy + 0.001 * sell + 0.0003503 * (buy + sell) * 1.18 + 0.00003 * buy
            q["ret"] = (sell - buy - ch) / buy; q["gross"] = q.pH / q.o1 - 1
            q = q[q.date.dt.year.isin(years)].sort_values(["sym", "k"])
            keep, last = [], {}
            for i, r in zip(q.index, q.itertuples()):   # one position per underlying per signal at a time
                if r.k >= last.get(r.sym, -10**9) + H: keep.append(i); last[r.sym] = r.k
            q = q.loc[keep]
            for kd, s in (("index", q[q.idx]), ("stock", q[~q.idx])):
                if len(s) < 30: continue
                out.append(dict(signal=name, hold=f"{H}d", kind=kd, n=len(s), gross=round(s.gross.mean() * 100, 2),
                                net=round(s.ret.mean() * 100, 2), median=round(s.ret.median() * 100, 1),
                                win=round((s.ret > 0).mean() * 100), t=round(tstat(s.groupby("date").ret.mean()), 2),
                                **{f"y{y}": round(v.ret.mean() * 100, 1) for y, v in s.groupby(s.date.dt.year)}))
    pd.set_option("display.width", 250)
    print(pd.DataFrame(out).sort_values("t", ascending=False).to_string(index=False))

if __name__ == "__main__":
    main()
