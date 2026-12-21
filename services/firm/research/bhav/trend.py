"""Daily trend-pullback and reversal-pullback setups, traded with ATM monthly options at real NSE prices.

Underlying: continuous back-adjusted near-month future (returns taken within the same contract).
Signals at day t's close; trade = buy ATM CE (long) / PE (short) at t+1's open, sell at the close H sessions
later (labels from build.py, net of costs). Benchmarks on the same day and side:
  xs  = the average option return across all universe stocks (strips market + "options in general")
  nifty = the NIFTY ATM option (strips the index direction)
Dev 2022-2025; 2026 printed separately (HOLDOUT=1).
    uv run python research/bhav/trend.py
"""
import glob, math, os
import numpy as np, pandas as pd
ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")

def tstat(x):
    x = np.asarray(x, float); x = x[~np.isnan(x)]
    return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else 0.0

def futures():
    p = ROOT + "bhav_fut_cont.parquet"
    if os.path.exists(p):
        return pd.read_parquet(p)
    fs = sorted(glob.glob(ROOT + "bhav/*.parquet"))
    f = pd.concat([pd.read_parquet(x, columns=["date", "sym", "inst", "idx", "expiry", "open", "high", "low", "close", "vol"])
                   .query("inst == 'FUT'") for x in fs])
    f["date"] = pd.to_datetime(f.date); f["expiry"] = pd.to_datetime(f.expiry)
    f = f[f.expiry > f.date].sort_values(["sym", "date", "expiry"])
    near = f.groupby(["sym", "date"]).head(1).set_index(["sym", "date"])
    allc = f.set_index(["sym", "date", "expiry"]).close
    out = []
    for sym, g in near.groupby(level=0):
        g = g.droplevel(0)
        dates = g.index
        prev_exp = g.expiry.shift(1)
        r = []
        for i, d in enumerate(dates):
            if i == 0: r.append(0.0); continue
            pe, pd_ = prev_exp.iloc[i], dates[i - 1]
            c1 = allc.get((sym, d, pe), np.nan); c0 = allc.get((sym, pd_, pe), np.nan)
            r.append(c1 / c0 - 1 if c0 and c0 > 0 and not np.isnan(c1) else 0.0)
        adj = 100 * np.cumprod(1 + np.array(r))
        k = adj / g.close.values
        out.append(pd.DataFrame({"sym": sym, "date": dates, "idx": g.idx.values, "c": adj, "o": g.open.values * k,
                                 "h": g.high.values * k, "l": g.low.values * k}))
    out = pd.concat(out, ignore_index=True)
    out.to_parquet(p)
    return out

def indicators(g):
    c, h, l = g.c, g.h, g.l
    g["ema20"] = c.ewm(span=20, adjust=False).mean()
    g["sma50"] = c.rolling(50).mean(); g["sma200"] = c.rolling(200).mean()
    d = c.diff(); up = d.clip(lower=0).ewm(alpha=1/3, adjust=False).mean(); dn = (-d.clip(upper=0)).ewm(alpha=1/3, adjust=False).mean()
    g["rsi3"] = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    g["hh20"] = h.rolling(20).max().shift(1); g["ll20"] = l.rolling(20).min().shift(1)
    g["below50_25"] = (c < g.sma50).rolling(25).sum()
    g["above50_25"] = (c > g.sma50).rolling(25).sum()
    return g

def signals(g):
    c, h, l = g.c, g.h, g.l
    ph, pl = h.shift(1), l.shift(1)
    upt = (c > g.sma50) & (g.sma50 > g.sma50.shift(10)) & (c > g.sma200)
    dnt = (c < g.sma50) & (g.sma50 < g.sma50.shift(10)) & (c < g.sma200)
    touch_up = (l <= g.ema20).rolling(5).max().astype(bool)
    touch_dn = (h >= g.ema20).rolling(5).max().astype(bool)
    rsi_lo = (g.rsi3 < 20).rolling(3).max().astype(bool); rsi_hi = (g.rsi3 > 80).rolling(3).max().astype(bool)
    s = {}
    # trend pullback: pullback (EMA20 touch or RSI3 extreme) inside a trend, then resumption (close beyond prior bar)
    s["TP_ema_resume"] = (upt & touch_up & (c > ph), dnt & touch_dn & (c < pl))
    s["TP_rsi_resume"] = (upt & rsi_lo & (c > ph), dnt & rsi_hi & (c < pl))
    s["TP_rsi_dip"] = (upt & (g.rsi3 < 20), dnt & (g.rsi3 > 80))          # buy the dip itself, no confirmation
    s["TP_ema_dip"] = (upt & (l <= g.ema20) & (c >= g.ema20 * 0.99), dnt & (h >= g.ema20) & (c <= g.ema20 * 1.01))
    # reversal pullback: after a downtrend, a 20-day-high break, a pullback that holds above the pre-break low,
    # then resumption; mirror for tops
    brk_up = (c > g.hh20) & (g.below50_25.shift(1) >= 15)
    brk_dn = (c < g.ll20) & (g.above50_25.shift(1) >= 15)
    def after_break(brk, up):
        out = np.zeros(len(g), bool); bi = None
        cc, hh, ll, low_before, high_before = c.values, h.values, l.values, g.ll20.values, g.hh20.values
        bclose = None; pulled = False; extreme = None
        for i in range(len(g)):
            if brk.values[i]:
                bi, bclose, pulled, extreme = i, cc[i], False, (low_before[i] if up else high_before[i]); continue
            if bi is None or i - bi > 10: bi = None; continue
            if up:
                if ll[i] < extreme: bi = None; continue
                if cc[i] < bclose: pulled = True
                elif pulled and cc[i] > hh[i - 1]: out[i] = True; bi = None
            else:
                if hh[i] > extreme: bi = None; continue
                if cc[i] > bclose: pulled = True
                elif pulled and cc[i] < ll[i - 1]: out[i] = True; bi = None
        return pd.Series(out, index=g.index)
    s["REV_pullback"] = (after_break(brk_up, True), after_break(brk_dn, False))
    s["REV_break"] = (brk_up, brk_dn)                                     # the break itself, for reference
    return s

def main():
    fut = futures()
    ds = pd.read_parquet(ROOT + "bhav_ds_raw.parquet", columns=["date", "sym", "kind", "idx", "y_c_3", "y_p_3", "y_c_5", "y_p_5", "y_c_10", "y_p_10", "vol_CE", "vol_PE"])
    ds["date"] = pd.to_datetime(ds.date)
    liq = (ds[(ds.date < "2026-01-01") & ~ds.idx].pipe(lambda x: x.vol_CE + x.vol_PE)).groupby(ds.sym).median().sort_values(ascending=False)
    uni = set(liq.index[:100]) | {"NIFTY", "BANKNIFTY"}
    lab = {}
    for H in (3, 5, 10):
        x = ds[ds.kind == f"h{H}"].set_index(["sym", "date"])[[f"y_c_{H}", f"y_p_{H}"]]
        x.columns = ["c", "p"]; lab[H] = x
    rows = []
    for sym, g in fut[fut.sym.isin(uni)].groupby("sym"):
        g = indicators(g.sort_values("date").reset_index(drop=True))
        for name, (lo, sh) in signals(g).items():
            for side, m in (("CE", lo), ("PE", sh)):
                idxs = np.flatnonzero(m.fillna(False).values)
                last = -99
                for i in idxs:
                    if i - last < 5: continue
                    last = i
                    fr = {H: (g.c.iloc[i + H] / g.o.iloc[i + 1] - 1) * (1 if side == "CE" else -1) if i + H < len(g) else np.nan for H in (3, 5, 10)}
                    rows.append(dict(setup=name, sym=sym, idx=sym in ("NIFTY", "BANKNIFTY"), date=g.date.iloc[i], side=side, **{f"u{H}": fr[H] for H in fr}))
    sg = pd.DataFrame(rows)
    # attach option labels and benchmarks
    for H in (3, 5, 10):
        L = lab[H]
        key = list(zip(sg.sym, sg.date))
        c = L.c.reindex(key).values; p = L.p.reindex(key).values
        sg[f"o{H}"] = np.where(sg.side == "CE", c, p)
        stocks = L[~L.index.get_level_values(0).isin(["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"]) & L.index.get_level_values(0).isin(uni)]
        xs = stocks.groupby(level=1).mean()
        sg[f"xs{H}"] = np.where(sg.side == "CE", xs.c.reindex(sg.date).values, xs.p.reindex(sg.date).values)
        n = L.xs("NIFTY", level=0)
        sg[f"nf{H}"] = np.where(sg.side == "CE", n.c.reindex(sg.date).values, n.p.reindex(sg.date).values)
    sg.to_parquet(ROOT + "bhav_trend_signals.parquet")
    years = [2022, 2023, 2024, 2025] + ([2026] if os.environ.get("HOLDOUT") else [])
    sg = sg[sg.date.dt.year.isin(years)]
    out = []
    for (setup, grp), s0 in sg.groupby(["setup", sg.idx.map({True: "index", False: "stocks"})]):
        for side in ("CE", "PE", "both"):
            s1 = s0 if side == "both" else s0[s0.side == side]
            for H in (3, 5, 10):
                s = s1.dropna(subset=[f"o{H}"])
                if len(s) < 20: continue
                ex = s[f"o{H}"] - s[f"xs{H}"]
                out.append(dict(setup=setup, grp=grp, side=side, H=H, n=len(s), und=round(s[f"u{H}"].mean() * 100, 2),
                                opt=round(s[f"o{H}"].mean() * 100, 1), med=round(s[f"o{H}"].median() * 100, 0),
                                t=round(tstat(s.groupby("date")[f"o{H}"].mean()), 2),
                                vs_xs=round(ex.mean() * 100, 1), t_xs=round(tstat(ex.groupby(s.date).mean()), 2),
                                vs_nifty=round((s[f"o{H}"] - s[f"nf{H}"]).mean() * 100, 1),
                                **{f"y{y}": round(v[f"o{H}"].mean() * 100, 0) for y, v in s.groupby(s.date.dt.year)}))
    pd.set_option("display.width", 260); pd.set_option("display.max_rows", 500)
    r = pd.DataFrame(out)
    print(r.to_string(index=False))
    print(f"\ntests: {len(r)}; Bonferroni |t| > {3.3 if len(r) > 100 else 3.1}")

if __name__ == "__main__":
    main()
