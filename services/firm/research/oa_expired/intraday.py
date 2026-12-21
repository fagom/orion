"""Intraday NIFTY option buying on REAL minute option prices (Dhan expired-options data via OpenAlgo).

Signals on the spot minute path; trade = buy the ATM weekly (nearest-expiry) CE/PE at the next minute's open.
Fills: half-spread max(0.15%, ₹0.10) each side (measured NIFTY ATM median 0.11%), ₹20/order, STT 0.1% on the
sell, exchange 0.035% + 18% GST, stamp 0.003%; lot 75 for the fixed ₹ fees.
Every strategy is compared with RANDOM entries (same day, same window, random side, same exit rule).
Dev 2022-2025; HOLDOUT=1 adds 2026.   uv run python research/oa_expired/intraday.py
"""
import math, os, glob
import numpy as np, pandas as pd
from panel import day_frames, ROOT

LOT = 75
RNG = np.random.default_rng(7)

def hs(px):
    return max(0.0015 * px, 0.10)

def ret(entry_px, exit_px):
    b = entry_px + hs(entry_px); s = max(exit_px - hs(exit_px), 0.0)
    fees = (40 * 1.18) / LOT + 0.001 * s + 0.0003503 * (b + s) * 1.18 + 0.00003 * b
    return (s - b - fees) / b

def tstat(x):
    x = np.asarray(x, float); x = x[~np.isnan(x)]
    return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else 0.0

EXITS = {
    "stop25_tgt50": dict(stop=0.25, tgt=0.50),
    "stop30_tgt100": dict(stop=0.30, tgt=1.00),
    "stop50_time": dict(stop=0.50, tgt=None),
    "trail": dict(stop=0.30, tgt=None, trail=0.30, arm=0.30),
    "chart_stop": dict(stop=0.60, tgt=None, chart=True),
}
SCALP = {"scalp_t10_s6_15m": dict(stop=0.06, tgt=0.10, maxmin=15), "scalp_t20_s10_30m": dict(stop=0.10, tgt=0.20, maxmin=30)}

def simulate(opt, spot, t_entry, side, ex, end_t, inval=None):
    """opt: minute bars of one fixed contract (index t). Returns net return or None."""
    o = opt[opt.index >= t_entry]
    if o.empty or o.index[0] - t_entry > pd.Timedelta(minutes=2):
        return None
    e = o.open.iloc[0]
    if not e or e < 2:
        return None
    stop_px = e * (1 - ex["stop"]); tgt_px = e * (1 + ex["tgt"]) if ex.get("tgt") else None
    peak, armed = e, False
    end = t_entry + pd.Timedelta(minutes=ex["maxmin"]) if ex.get("maxmin") else end_t
    for t, r in o.iterrows():
        if t > end:
            return ret(e, last)
        if r.low <= stop_px:
            return ret(e, stop_px)
        if tgt_px and r.high >= tgt_px:
            return ret(e, tgt_px)
        if ex.get("chart") and inval is not None and t in spot.index:
            s = spot.loc[t]
            if (side == "CE" and s < inval) or (side == "PE" and s > inval):
                return ret(e, r.close)
        if ex.get("trail"):
            peak = max(peak, r.high)
            if peak >= e * (1 + ex["arm"]):
                armed = True
            if armed:
                stop_px = max(stop_px, e, peak * (1 - ex["trail"]))
        last = r.close
    return ret(e, last)

def contract(bars, spot_now, side, t):
    try:
        strikes = bars.xs(t, level=0).index.get_level_values(0).unique()
    except KeyError:
        return None
    if len(strikes) == 0:
        return None
    k = strikes[np.argmin(np.abs(strikes - spot_now))]
    try:
        return bars.xs((k, side), level=(1, 2))
    except KeyError:
        return None

def signals(d, spot, is_expiry):
    """List of (strategy, signal minute, side, invalidation level)."""
    out = []
    s = spot
    t0 = s.index[0].normalize()
    T = lambda hhmm: t0 + pd.Timedelta(hours=int(hhmm[:2]), minutes=int(hhmm[3:]))
    for mins, name in ((15, "ORB15"), (30, "ORB30")):
        rng = s[(s.index < T("09:15") + pd.Timedelta(minutes=mins))]
        if len(rng) < mins * 0.8: continue
        hi, lo = rng.max(), rng.min()
        after = s[(s.index >= T("09:15") + pd.Timedelta(minutes=mins)) & (s.index <= T("13:00"))]
        up = after[after > hi]; dn = after[after < lo]
        first = min([x for x in (up.index[:1].tolist() + dn.index[:1].tolist())], default=None)
        if first is not None:
            side = "CE" if (len(up) and up.index[0] == first) else "PE"
            out.append((name, first, side, lo if side == "CE" else hi))
    b5 = s.resample("5min", label="right", closed="right").agg(["first", "max", "min", "last"]).dropna()
    b5.columns = ["o", "h", "l", "c"]
    ema = b5.c.ewm(span=20, adjust=False).mean()
    n = 0
    for i in range(23, len(b5)):
        t = b5.index[i]
        if not (T("10:00") <= t <= T("14:30")) or n >= 2: continue
        up = b5.c.iloc[i] > ema.iloc[i] and ema.iloc[i] > ema.iloc[i - 3] and (b5.l.iloc[i - 3:i] <= ema.iloc[i - 3:i]).any() and b5.c.iloc[i] > b5.h.iloc[i - 1]
        dn = b5.c.iloc[i] < ema.iloc[i] and ema.iloc[i] < ema.iloc[i - 3] and (b5.h.iloc[i - 3:i] >= ema.iloc[i - 3:i]).any() and b5.c.iloc[i] < b5.l.iloc[i - 1]
        if up or dn:
            out.append(("EMA_pullback_5m", t, "CE" if up else "PE", b5.l.iloc[i - 3:i + 1].min() if up else b5.h.iloc[i - 3:i + 1].max())); n += 1
    r5 = b5.c.pct_change()
    n = 0
    for i in range(7, len(b5)):
        t = b5.index[i]
        if not (T("10:00") <= t <= T("14:30")) or n >= 2: continue
        sd = r5.iloc[1:i].std()
        if sd > 0 and abs(r5.iloc[i]) > 2.5 * sd:
            side = "CE" if r5.iloc[i] > 0 else "PE"
            out.append(("momentum_burst", t, side, b5.o.iloc[i])); n += 1
    if is_expiry:
        aft = s[s.index >= T("13:30")]
        hi, lo = s[s.index < T("13:30")].max(), s[s.index < T("13:30")].min()
        up = aft[(aft > hi) & (aft.index <= T("15:00"))]; dn = aft[(aft < lo) & (aft.index <= T("15:00"))]
        first = min(up.index[:1].tolist() + dn.index[:1].tolist(), default=None)
        if first is not None:
            side = "CE" if (len(up) and up.index[0] == first) else "PE"
            out.append(("expiry_pm_breakout", first, side, lo if side == "CE" else hi))
    h15 = s.rolling(15).max().shift(1); l15 = s.rolling(15).min().shift(1)
    last_t = None
    for t in s.index[30:]:
        if not (T("09:45") <= t <= T("14:45")): continue
        if last_t is not None and t - last_t < pd.Timedelta(minutes=30): continue
        if s.loc[t] > h15.loc[t] or s.loc[t] < l15.loc[t]:
            out.append(("scalp_15m_break", t, "CE" if s.loc[t] > h15.loc[t] else "PE", None)); last_t = t
    return out

def main():
    years = {2022, 2023, 2024, 2025} | ({2026} if os.environ.get("HOLDOUT") else set())
    bh = pd.read_parquet(ROOT + "bhav_nifty_opt.parquet", columns=["expiry"])
    expiries = set(pd.to_datetime(bh.expiry.unique()).date)
    rows = []
    for d, spot, bars in day_frames():
        if d.year not in years or len(spot) < 300: continue
        is_exp = d in expiries
        t0 = spot.index[0].normalize(); end_t = t0 + pd.Timedelta(hours=15, minutes=15 if not is_exp else 25)
        for strat, t, side, inval in signals(d, spot, is_exp):
            te = t + pd.Timedelta(minutes=1)
            # random control: same day, a random minute in the same window, random side
            lo_t, hi_t = t0 + pd.Timedelta(minutes=45), t0 + pd.Timedelta(hours=14, minutes=30)
            tr = lo_t + pd.Timedelta(minutes=int(RNG.integers(0, int((hi_t - lo_t).total_seconds() // 60))))
            sr = "CE" if RNG.random() < 0.5 else "PE"
            for kind, tt, sd in (("signal", te, side), ("random", tr, sr)):
                if tt not in spot.index: continue
                opt = contract(bars, spot.loc[tt], sd, tt)
                if opt is None: continue
                exits = SCALP if strat == "scalp_15m_break" else EXITS
                for en, ex in exits.items():
                    if en == "chart_stop" and inval is None: continue
                    inv = inval if kind == "signal" else (spot.loc[tt] * (0.997 if sd == "CE" else 1.003))
                    r = simulate(opt, spot, tt, sd, ex, end_t, inv)
                    if r is not None:
                        rows.append(dict(date=d, expiry=is_exp, strat=strat, exit=en, kind=kind, side=sd, ret=r))
    t = pd.DataFrame(rows)
    t.to_parquet(ROOT + "oa_intraday_trades.parquet")
    out = []
    for (strat, ex, e), g in t.groupby(["strat", "exit", "expiry"]):
        s = g[g.kind == "signal"]; r = g[g.kind == "random"]
        if len(s) < 20: continue
        out.append(dict(strat=strat, exit=ex, day="expiry" if e else "normal", n=len(s), net=round(s.ret.mean() * 100, 1),
                        med=round(s.ret.median() * 100), win=round((s.ret > 0).mean() * 100), t=round(tstat(s.ret), 2),
                        random=round(r.ret.mean() * 100, 1), edge=round((s.ret.mean() - r.ret.mean()) * 100, 1),
                        **{f"y{y}": round(v.ret.mean() * 100, 1) for y, v in s.groupby(pd.to_datetime(s.date).dt.year)}))
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 200)
    print(pd.DataFrame(out).sort_values("t", ascending=False).to_string(index=False))
    print(f"\ndays {t.date.nunique()}, tests {len(out)}")

if __name__ == "__main__":
    main()
