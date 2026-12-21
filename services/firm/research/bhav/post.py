"""Post-results drift with cheap options: after the results-day reaction, buy in its direction.

    uv run python research/bhav/post.py          # dev 2022-2025; HOLDOUT=1 adds 2026

Event: day A+1 is when ATM IV (same monthly expiry) has fallen >= 15% from A's close (results digested).
Everything used is known at A+1's close: the reaction = future's move from A's close to A+1's close, in units
of daily sigma (20-day realised vol before A). Trade at A+2's open: buy the ATM CE after a reaction >= +z,
the ATM PE after <= -z (strike/expiry from A+1's close, expiry >= 18 days), sell at the close H sessions later.
Also "straddle": buy both legs regardless of direction (tests whether post-crush IV is too cheap).
"""
import glob, math, os
import numpy as np, pandas as pd
ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
def tstat(x):
    x = np.asarray(x, float); return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else 0.0

def main():
    ds = pd.read_parquet(ROOT + "bhav_ds_raw.parquet", columns=["date", "sym", "kind", "idx", "exp", "strike", "iv", "ce", "pe", "F", "vol_CE", "vol_PE"])
    ds = ds[(~ds.idx) & (ds.kind == "h10")].sort_values(["sym", "date"])
    liq = (ds[ds.date < "2026-01-01"].vol_CE + ds[ds.date < "2026-01-01"].vol_PE).groupby(ds.sym).median().sort_values(ascending=False)
    ds = ds[ds.sym.isin(liq.index[:150])]
    days = np.array(sorted(ds.date.unique())); pos = {d: i for i, d in enumerate(days)}
    ds["k"] = ds.date.map(pos)
    g = ds.groupby("sym")
    ds["iv_next"] = g.iv.shift(-1); ds["exp_next"] = g.exp.shift(-1); ds["k_next"] = g.k.shift(-1); ds["F_next"] = g.F.shift(-1)
    lr = np.log(ds.F) - np.log(g.F.shift(1))
    ds["sd"] = lr.groupby(ds.sym).transform(lambda s: s.rolling(20).std())
    cand = ds[(ds.exp_next == ds.exp) & (ds.k_next == ds.k + 1) & (ds.iv_next / ds.iv <= 0.85)]
    ev = []
    for sym, c in cand.groupby("sym"):
        last = -999
        for r in c.itertuples():
            if r.k - last >= 40:
                ev.append((sym, r.k, (math.log(r.F_next / r.F)) / r.sd if r.sd > 0 else np.nan)); last = r.k
    ev = pd.DataFrame(ev, columns=["sym", "kA", "z"]).dropna()
    print(f"events {len(ev)}; |z|>=1: {(ev.z.abs() >= 1).mean():.0%}, |z|>=2: {(ev.z.abs() >= 2).mean():.0%}")
    fs = sorted(glob.glob(ROOT + "bhav/*.parquet"))
    opt = pd.concat([pd.read_parquet(f, columns=["date", "sym", "inst", "idx", "expiry", "strike", "cp", "open", "close", "settle", "vol"]) for f in fs])
    opt = opt[(opt.inst == "OPT") & (~opt.idx) & opt.sym.isin(ev.sym.unique())]
    opt["date"] = pd.to_datetime(opt.date); opt["expiry"] = pd.to_datetime(opt.expiry)
    opt["px"] = np.where(opt.vol > 0, opt.close, opt.settle)
    look = opt.set_index(["sym", "expiry", "strike", "cp", "date"])[["open", "px", "vol"]].sort_index()
    base = ds.set_index(["sym", "k"])[["exp", "strike", "ce", "pe"]]
    years = [2022, 2023, 2024, 2025] + ([2026] if os.environ.get("HOLDOUT") else [])
    rows = []
    for r in ev.itertuples():
        kd, ke = r.kA + 1, r.kA + 2      # decision at A+1 close, entry at A+2 open
        if (r.sym, kd) not in base.index: continue
        b = base.loc[(r.sym, kd)]
        for H in (3, 5, 10):
            kx = ke + H - 1
            if kx >= len(days): continue
            leg = {}
            for cp, p_prev in (("CE", b.ce), ("PE", b.pe)):
                try:
                    a = look.loc[(r.sym, b.exp, b.strike, cp, days[ke])]; z = look.loc[(r.sym, b.exp, b.strike, cp, days[kx])]
                except KeyError:
                    continue
                if a.vol > 0 and a.open >= 2.0 and 0.5 <= a.open / p_prev <= 2.0:
                    leg[cp] = (a.open, z.px)
            def ret(legs, hs=0.0075):
                p0 = sum(v[0] for v in legs); p1 = sum(v[1] for v in legs)
                buy = p0 * (1 + hs); sell = p1 * (1 - hs)
                ch = 0.0015 * buy + 0.001 * sell + 0.0003503 * (buy + sell) * 1.18 + 0.00003 * buy
                return (sell - buy - ch) / buy, p1 / p0 - 1
            A = days[r.kA]
            if "CE" in leg and "PE" in leg:
                n, gr = ret([leg["CE"], leg["PE"]]); rows.append(dict(kind="straddle", H=H, z=r.z, A=A, sym=r.sym, ret=n, gross=gr))
            side = "CE" if r.z > 0 else "PE"
            if side in leg:
                n, gr = ret([leg[side]]); rows.append(dict(kind="drift", H=H, z=r.z, A=A, sym=r.sym, ret=n, gross=gr))
    t = pd.DataFrame(rows); t = t[t.A.dt.year.isin(years)]
    out = []
    for kind in ("drift", "straddle"):
        for zmin in ((0, 1, 2, 3) if kind == "drift" else (0, 2)):
            for H in (3, 5, 10):
                s = t[(t.kind == kind) & (t.H == H) & (t.z.abs() >= zmin)].sort_values("A")
                if len(s) < 30: continue
                h = len(s) // 2
                out.append(dict(trade=kind, min_abs_z=zmin, hold=f"{H}d", n=len(s), gross=round(s.gross.mean() * 100, 2),
                                net=round(s.ret.mean() * 100, 2), median=round(s.ret.median() * 100, 1),
                                win=round((s.ret > 0).mean() * 100), t=round(tstat(s.groupby("A").ret.mean()), 2),
                                half1=round(s.ret.iloc[:h].mean() * 100, 1), half2=round(s.ret.iloc[h:].mean() * 100, 1),
                                **{f"y{y}": round(v.ret.mean() * 100, 1) for y, v in s.groupby(s.A.dt.year)}))
    pd.set_option("display.width", 250)
    print(pd.DataFrame(out).to_string(index=False))
    t.to_parquet(ROOT + "bhav_post_trades.parquet")

if __name__ == "__main__":
    main()
