"""Pre-results IV run-up: buy the ATM straddle a few sessions before a stock's results, sell before they land.

    uv run python research/bhav/events.py           # dev years 2022-2025; HOLDOUT=1 adds 2026

Results days are found from real IV: day A is a results day when the ATM IV of a monthly expiry (the same
expiry on both days) falls >= 15% from A's close to A+1's close after rising >= 10% over the ten sessions
before A. (Live, A is known from the board-meeting notice that SEBI requires >= 2 working days ahead, so
entries 1-2 sessions before A use public information; 3 and 5 may not.)
Trade: ATM strike and expiry fixed from the close before entry (expiry >= 18 days out, so it outlives A);
buy CE+PE at the entry day's real open; exit at A's close ("pre") or A+1's close ("through").
"""
import glob, math, os
import numpy as np, pandas as pd

ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
HS = 0.01  # stock option half-spread

def tstat(x):
    x = np.asarray(x, float); return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else 0.0

def main():
    ds = pd.read_parquet(ROOT + "bhav_ds_raw.parquet", columns=["date", "sym", "kind", "idx", "exp", "strike", "iv", "ce", "pe", "F"])
    ds = ds[(~ds.idx) & (ds.kind == "h10")].sort_values(["sym", "date"])
    days = np.array(sorted(ds.date.unique())); pos = {d: i for i, d in enumerate(days)}
    ds["k"] = ds.date.map(pos)
    # --- detect results days
    g = ds.groupby("sym")
    ds["iv_next"] = g.iv.shift(-1); ds["exp_next"] = g.exp.shift(-1); ds["k_next"] = g.k.shift(-1)
    ds["iv_10"] = g.iv.shift(10)
    cand = ds[(ds.exp_next == ds.exp) & (ds.k_next == ds.k + 1) & (ds.iv_next / ds.iv <= 0.85) & (ds.iv / ds.iv_10 >= 1.10)]
    ev = []
    for sym, c in cand.groupby("sym"):
        last = -999
        for r in c.itertuples():
            if r.k - last >= 40:
                ev.append((sym, r.k)); last = r.k
    ev = pd.DataFrame(ev, columns=["sym", "kA"])
    ev["A"] = days[ev.kA.values]
    per = ev.groupby([ev.sym, ev.A.dt.year]).size()
    print(f"results days found: {len(ev)} across {ev.sym.nunique()} stocks; per stock-year median {per.median():.0f} (expect ~4)")

    # --- prices
    fs = sorted(glob.glob(ROOT + "bhav/*.parquet"))
    opt = pd.concat([pd.read_parquet(f, columns=["date", "sym", "inst", "idx", "expiry", "strike", "cp", "open", "close", "settle", "vol"]) for f in fs])
    opt = opt[(opt.inst == "OPT") & (~opt.idx) & opt.sym.isin(ev.sym.unique())]
    opt["date"] = pd.to_datetime(opt.date); opt["expiry"] = pd.to_datetime(opt.expiry)
    opt["px"] = np.where(opt.vol > 0, opt.close, opt.settle)
    look = opt.set_index(["sym", "expiry", "strike", "cp", "date"])[["open", "px", "vol"]].sort_index()
    base = ds.set_index(["sym", "k"])[["exp", "strike", "ce", "pe"]]

    years = [2022, 2023, 2024, 2025] + ([2026] if os.environ.get("HOLDOUT") else [])
    rows = []
    for L in (1, 2, 3, 5):
        for exit_ in ("pre", "through", "early"):   # early: exit at the close of the session before A
            for r in ev.itertuples():
                ke = r.kA - L; kx = r.kA + {"through": 1, "pre": 0, "early": -1}[exit_]
                if kx <= ke and exit_ == "early": continue
                if ke - 1 < 0 or kx >= len(days) or (r.sym, ke - 1) not in base.index: continue
                b = base.loc[(r.sym, ke - 1)]
                tot0 = tot1 = 0.0; ok = True
                for cp, p_prev in (("CE", b.ce), ("PE", b.pe)):
                    try:
                        a = look.loc[(r.sym, b.exp, b.strike, cp, days[ke])]; z = look.loc[(r.sym, b.exp, b.strike, cp, days[kx])]
                    except KeyError:
                        ok = False; break
                    if not (a.vol > 0 and a.open >= 2.0 and 0.5 <= a.open / p_prev <= 2.0): ok = False; break
                    tot0 += a.open; tot1 += z.px
                if not ok: continue
                buy = tot0 * (1 + HS); sell = tot1 * (1 - HS)
                charges = 0.0015 * buy + 0.001 * sell + 0.0003503 * (buy + sell) * 1.18 + 0.00003 * buy
                rows.append(dict(L=L, exit=exit_, sym=r.sym, A=r.A, ret=(sell - buy - charges) / buy,
                                 gross=(tot1 - tot0) / tot0))
    t = pd.DataFrame(rows); t = t[t.A.dt.year.isin(years)]
    out = []
    for (L, ex), g_ in t.groupby(["L", "exit"]):
        h = len(g_) // 2; g_ = g_.sort_values("A")
        out.append(dict(entry=f"{L} sessions before", exit=ex, n=len(g_), avg_pct=round(g_.ret.mean() * 100, 2),
                        median_pct=round(g_.ret.median() * 100, 2), gross_pct=round(g_.gross.mean() * 100, 2),
                        win=round((g_.ret > 0).mean() * 100), t=round(tstat(g_.groupby("A").ret.mean()), 2),
                        first_half=round(g_.ret.iloc[:h].mean() * 100, 2), second_half=round(g_.ret.iloc[h:].mean() * 100, 2),
                        **{f"y{y}": round(x.ret.mean() * 100, 1) for y, x in g_.groupby(g_.A.dt.year)}))
    pd.set_option("display.width", 250)
    print(pd.DataFrame(out).to_string(index=False))
    t.to_parquet(ROOT + "bhav_events_trades.parquet")

if __name__ == "__main__":
    main()
