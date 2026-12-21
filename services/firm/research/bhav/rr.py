"""Risk:reward on the daily pullback setups, with real option prices (daily bars).

A) What the time-exit tests actually got: win rate, average win / average loss.
B) Premium stop/target: stop at -S% of premium, target at +T%; daily option high/low (both hit same day = stop).
C) Chart-based, per trade: stop = lowest low of the last 5 sessions (the pullback low), target = 20-day high
   (mirror for shorts). Per-trade R:R = (target - entry) / (entry - stop) on the underlying; keep trades with R:R >= m.
   Exit when the underlying's daily range touches stop or target (both = stop), at that day's option close; else at
   the 10th session's close. Max 10 sessions; contract = ATM monthly with >= 18 days (never expires in the hold).
Dev 2022-2025 unless HOLDOUT=1.
"""
import glob, math, os
import numpy as np, pandas as pd
ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
HS = {True: 0.005, False: 0.01}

def tstat(x):
    x = np.asarray(x, float); x = x[~np.isnan(x)]
    return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else 0.0

def net(buy_px, sell_px, idx):
    hs = HS[idx]; b, s = buy_px * (1 + hs), sell_px * (1 - hs)
    ch = 0.0015 * b + 0.001 * s + 0.0003503 * (b + s) * 1.18 + 0.00003 * b
    return (s - b - ch) / b

def main():
    years = [2022, 2023, 2024, 2025] + ([2026] if os.environ.get("HOLDOUT") else [])
    sg = pd.read_parquet(ROOT + "bhav_trend_signals.parquet")
    sg = sg[sg.setup.isin(["TP_rsi_dip", "TP_ema_dip", "TP_ema_resume", "TP_rsi_resume", "REV_pullback"])]
    sg = sg[sg.date.dt.year.isin(years)].copy()
    # A) what time exits got
    print("A) time exits, 5 sessions (stocks+index):")
    for setup, s in sg.dropna(subset=["o5"]).groupby("setup"):
        w, l = s.o5[s.o5 > 0], s.o5[s.o5 <= 0]
        print(f"  {setup:14s} n {len(s):5d} win {len(w)/len(s)*100:3.0f}%  avg win {w.mean()*100:+5.0f}%  avg loss {l.mean()*100:+5.0f}%  "
              f"payoff {w.mean()/-l.mean():.2f}  breakeven payoff {(1-len(w)/len(s))/(len(w)/len(s)):.2f}")
    fut = pd.read_parquet(ROOT + "bhav_fut_cont.parquet").sort_values(["sym", "date"])
    fut["ll5"] = fut.groupby("sym").l.transform(lambda x: x.rolling(5).min())
    fut["hh5"] = fut.groupby("sym").h.transform(lambda x: x.rolling(5).max())
    fut["hh20"] = fut.groupby("sym").h.transform(lambda x: x.rolling(20).max())
    fut["ll20"] = fut.groupby("sym").l.transform(lambda x: x.rolling(20).min())
    F = {s: g.reset_index(drop=True) for s, g in fut.groupby("sym")}
    ds = pd.read_parquet(ROOT + "bhav_ds_raw.parquet", columns=["date", "sym", "kind", "exp", "strike"])
    ds = ds[ds.kind == "h10"]; ds["date"] = pd.to_datetime(ds.date)
    con = ds.set_index(["sym", "date"])[["exp", "strike"]]
    sg = sg.join(con, on=["sym", "date"]).dropna(subset=["exp"])
    days = sorted(pd.to_datetime([os.path.basename(f)[:10] for f in glob.glob(ROOT + "bhav/*.parquet")]))
    kpos = {d: i for i, d in enumerate(days)}
    # option daily bars for the contracts we need
    need = {}
    for r in sg.itertuples():
        i = kpos.get(r.date)
        if i is None: continue
        for j in range(i + 1, min(i + 11, len(days))):
            need.setdefault(days[j], set()).add((r.sym, pd.Timestamp(r.exp).date(), r.strike, r.side))
    bars = {}
    for d, keys in need.items():
        x = pd.read_parquet(ROOT + f"bhav/{d.date().isoformat()}.parquet", columns=["sym", "inst", "expiry", "strike", "cp", "open", "high", "low", "close", "settle", "vol"])
        x = x[x.inst == "OPT"]; x["c"] = np.where(x.vol > 0, x.close, x.settle)
        x = x.set_index(["sym", "expiry", "strike", "cp"])
        keys = [k for k in keys if k in x.index]
        for k, row in zip(keys, x.loc[keys, ["open", "high", "low", "c", "vol"]].itertuples(index=False)):
            bars[(d,) + k] = row
    trades = []
    for r in sg.itertuples():
        i = kpos.get(r.date); f = F[r.sym]
        fi = f.index[f.date == r.date]
        if i is None or len(fi) == 0 or i + 1 >= len(days): continue
        fi = fi[0]
        key = (r.sym, pd.Timestamp(r.exp).date(), r.strike, r.side)
        b0 = bars.get((days[i + 1],) + key)
        if b0 is None or not (b0.vol > 0 and b0.open >= 2): continue
        e = b0.open
        path = [bars.get((days[j],) + key) for j in range(i + 1, min(i + 11, len(days)))]
        if len(path) < 10 or any(p is None for p in path): continue
        long = r.side == "CE"
        u_entry = f.o.iloc[fi + 1] if fi + 1 < len(f) else np.nan
        stop_u = f.ll5.iloc[fi] if long else f.hh5.iloc[fi]
        tgt_u = f.hh20.iloc[fi] if long else f.ll20.iloc[fi]
        risk = (u_entry - stop_u) if long else (stop_u - u_entry)
        rew = (tgt_u - u_entry) if long else (u_entry - tgt_u)
        rr = rew / risk if risk > 0 else np.nan
        row = dict(setup=r.setup, sym=r.sym, idx=r.idx, date=r.date, side=r.side, rr=rr, risk_pct=risk / u_entry if u_entry else np.nan)
        # B) premium stop/target
        for S in (0.3, 0.5):
            for T in (0.5, 1.0, 1.5, 2.0):
                out = None
                for p in path:
                    if p.low <= e * (1 - S): out = e * (1 - S); break
                    if p.high >= e * (1 + T): out = e * (1 + T); break
                row[f"P{int(S*100)}_{int(T*100)}"] = net(e, out if out is not None else path[-1].c, r.idx)
        # C) chart stop/target, exit at that day's option close
        out = path[-1].c; hit = "time"
        if risk > 0 and rew > 0:
            for k, p in enumerate(path):
                fk = fi + 1 + k
                if fk >= len(f): break
                lo, hi = f.l.iloc[fk], f.h.iloc[fk]
                if (lo <= stop_u) if long else (hi >= stop_u): out, hit = p.c, "stop"; break
                if (hi >= tgt_u) if long else (lo <= tgt_u): out, hit = p.c, "target"; break
        row["C"] = net(e, out, r.idx); row["C_hit"] = hit
        row["T10"] = net(e, path[-1].c, r.idx)
        trades.append(row)
    t = pd.DataFrame(trades)
    t.to_parquet(ROOT + "bhav_rr_trades.parquet")
    print(f"\ntrades with full 10-session option path: {len(t)}")
    print("\nB) premium stop/target (stocks+index, all setups pooled and per setup): net avg %, t")
    cols = [c for c in t.columns if c.startswith("P")]
    res = []
    for setup, s in [("ALL", t)] + list(t.groupby("setup")):
        res.append(dict(setup=setup, n=len(s), time10=f"{s.T10.mean()*100:+.1f} ({tstat(s.groupby('date').T10.mean()):.1f})",
                        **{c: f"{s[c].mean()*100:+.1f} ({tstat(s.groupby('date')[c].mean()):.1f})" for c in cols}))
    pd.set_option("display.width", 300); print(pd.DataFrame(res).to_string(index=False))
    print("\nC) chart stop (pullback low) / target (20-day extreme), only trades with R:R >= m")
    print(f"   per-trade R:R spread: p10 {t.rr.quantile(.1):.2f}, median {t.rr.median():.2f}, p90 {t.rr.quantile(.9):.2f}; "
          f"stop distance median {t.risk_pct.median()*100:.1f}% of price")
    res = []
    for setup, s0 in [("ALL", t)] + list(t.groupby("setup")):
        for m in (0, 1, 1.5, 2, 3):
            s = s0[s0.rr >= m] if m else s0[s0.rr > 0]
            if len(s) < 20: continue
            hits = s.C_hit.value_counts(normalize=True)
            res.append(dict(setup=setup, min_rr=m, n=len(s), net=round(s.C.mean() * 100, 1), med=round(s.C.median() * 100), t=round(tstat(s.groupby("date").C.mean()), 2),
                            win=round((s.C > 0).mean() * 100), target_hit=round(hits.get("target", 0) * 100), stop_hit=round(hits.get("stop", 0) * 100),
                            **{f"y{y}": round(v.C.mean() * 100) for y, v in s.groupby(s.date.dt.year)}))
    print(pd.DataFrame(res).to_string(index=False))

if __name__ == "__main__":
    main()
