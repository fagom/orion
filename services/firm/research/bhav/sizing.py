"""(1) ₹1 lakh account: stake per position x max open positions, with real lot sizes; z-ordered and random-ordered.
(2) Market tailwind: each trade vs a NIFTY ATM monthly call bought/sold on the same days."""
import glob, math, os
import numpy as np, pandas as pd
ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
HS = 0.0075

def cost(o, p1, hs=HS):
    buy, sell = o * (1 + hs), p1 * (1 - hs)
    return buy, sell, 0.0015 * buy + 0.001 * sell + 0.0003503 * (buy + sell) * 1.18 + 0.00003 * buy

t = pd.read_parquet(ROOT + "bhav_replay_live.parquet")
tr = t[t.status == "traded"].copy()
alld = sorted(pd.to_datetime([os.path.basename(f)[:10] for f in glob.glob(ROOT + "bhav/*.parquet")]).date)
k = {d: i for i, d in enumerate(alld)}
tr["ke"] = [k[d] + 1 for d in tr.day]; tr["kx"] = tr.ke + 4
lots = pd.read_parquet(ROOT + "bhav_lots.parquet")
lots = lots[lots.month >= pd.Period("2024-08", "M")]
first = lots[lots.month == pd.Period("2024-08", "M")].set_index("sym").lot
lk = lots.set_index(["sym", "month"]).lot
def lot_of(sym, d):
    m = pd.Period(d, "M")
    if m < pd.Period("2024-08", "M"):
        return first.get(sym, np.nan)
    return lk.get((sym, m), first.get(sym, np.nan))
tr["lotq"] = [lot_of(s, alld[e]) for s, e in zip(tr.sym, tr.ke)]
print(f"trades {len(tr)}, lot known {tr.lotq.notna().mean():.0%}, one-lot cost median ₹{(tr.entry * tr.lotq).median():,.0f}, "
      f"p75 ₹{(tr.entry * tr.lotq).quantile(.75):,.0f}, p90 ₹{(tr.entry * tr.lotq).quantile(.9):,.0f}")
tr = tr[tr.lotq.notna()].sort_values(["ke"])
byday = {e: g for e, g in tr.groupby("ke")}

def sim(stake, slots, order="z", seed=0, capital=100_000, calls_only=False):
    rng = np.random.default_rng(seed)
    cash, open_, eq_curve, n, skipped, pnl_list = capital, [], [], 0, 0, []
    realised = 0.0
    for e in range(min(byday), max(tr.kx) + 1):
        for p in [p for p in open_ if p[0] < e]:      # positions sold at the close of their kx
            cash += p[1]; realised += p[2]; open_.remove(p)
        g = byday.get(e)
        if g is not None:
            if calls_only: g = g[g.side == "CE"]
            g = g.reindex(g.z.abs().sort_values(ascending=False).index) if order == "z" else g.sample(frac=1, random_state=int(rng.integers(1e9)))
            for r in g.itertuples():
                if len(open_) >= slots:
                    skipped += 1; continue
                buy, sell, ch = cost(r.entry, r.exit)
                per_lot = buy * r.lotq
                nl = math.floor(min(stake, cash) / per_lot)
                if nl < 1:
                    skipped += 1; continue
                cash -= nl * per_lot
                net = (sell - buy - ch) * nl * r.lotq - 40
                open_.append((r.kx, nl * per_lot + net, net)); n += 1; pnl_list.append(net)
        eq_curve.append(cash + sum(p[1] - p[2] for p in open_))   # open positions at cost
    eq = np.array(eq_curve); dd = (eq / np.maximum.accumulate(eq) - 1).min()
    return dict(trades=n, skipped=skipped, end=round(eq[-1]), max_dd=round(dd * 100), win=round(np.mean(np.array(pnl_list) > 0) * 100))

print("\n(1) ₹1L account, 2022-05..2026-11, no compounding beyond cash on hand")
rows = []
for stake, slots in [(45000, 2), (30000, 3), (20000, 5), (15000, 6), (10000, 10)]:
    for co in (False, True):
        z = sim(stake, slots, calls_only=co)
        rnd = [sim(stake, slots, "rand", s, calls_only=co)["end"] for s in range(200)]
        rows.append(dict(stake=stake, slots=slots, calls_only=co, **z, rand_p10=round(np.percentile(rnd, 10)),
                         rand_median=round(np.median(rnd)), rand_p90=round(np.percentile(rnd, 90)),
                         rand_below_1L=f"{np.mean(np.array(rnd) < 100000):.0%}"))
pd.set_option("display.width", 250); print(pd.DataFrame(rows).to_string(index=False))

# (2) NIFTY ATM monthly call over each trade's window
print("\n(2) Market tailwind")
need = sorted(set(tr.ke) | set(tr.kx))
nifty = {}
for i in need:
    x = pd.read_parquet(ROOT + f"bhav/{alld[i].isoformat()}.parquet")
    x = x[x.sym == "NIFTY"]
    x["px"] = np.where(x.vol > 0, x.close, x.settle)
    nifty[i] = x
res = []
for r in tr.itertuples():
    a, b = nifty[r.ke], nifty[r.kx]
    fa = a[a.inst == "FUT"].sort_values("expiry")
    if fa.empty: res.append((np.nan, np.nan)); continue
    F0 = fa.open.iloc[0]
    o = a[(a.inst == "OPT") & (a.cp == ("CE" if r.side == "CE" else "PE"))]
    o = o[(pd.to_datetime(o.expiry) - pd.Timestamp(alld[r.ke])).dt.days >= 18]
    if o.empty: res.append((np.nan, np.nan)); continue
    o = o[o.expiry == o.expiry.min()]
    row = o.iloc[(o.strike - F0).abs().argsort().iloc[0]]
    bb = b[(b.inst == "OPT") & (b.expiry == row.expiry) & (b.strike == row.strike) & (b.cp == row.cp)]
    fb = b[b.inst == "FUT"].sort_values("expiry").close.iloc[0]
    if bb.empty or row.open <= 0: res.append((fb / F0 - 1, np.nan)); continue
    buy, sell, ch = cost(row.open, bb.px.iloc[0], 0.005)
    res.append((fb / F0 - 1, (sell - buy - ch) / buy))
tr["nifty_move"], tr["nifty_opt"] = zip(*res)
v = tr.dropna(subset=["nifty_opt"])
print(f"n={len(v)}  stock option avg {v.ret.mean()*100:.1f}%  same-day NIFTY option (same side) avg {v.nifty_opt.mean()*100:.1f}%  "
      f"excess {(v.ret - v.nifty_opt).mean()*100:.1f}%  corr {v.ret.corr(v.nifty_opt):.2f}")
for side in ("CE", "PE"):
    s = v[v.side == side]
    up = s[s.nifty_move > 0]; dn = s[s.nifty_move <= 0]
    print(f"{side}: n {len(s)} | NIFTY up during hold: n {len(up)} avg {up.ret.mean()*100:.1f}% | NIFTY down: n {len(dn)} avg {dn.ret.mean()*100:.1f}%"
          f" | NIFTY option same windows {s.nifty_opt.mean()*100:.1f}%")
ex = v.ret - v.nifty_opt
q = pd.to_datetime(v.day).dt.to_period("Q")
tq = ex.groupby(q).mean(); print(f"excess quarter-t {tq.mean()/tq.std(ddof=1)*math.sqrt(len(tq)):.2f}, quarters positive {(tq>0).sum()}/{len(tq)}")
print(v.assign(y=pd.to_datetime(v.day).dt.year).groupby("y").apply(lambda g: pd.Series({"stock": g.ret.mean()*100, "nifty_opt": g.nifty_opt.mean()*100, "nifty_move": g.nifty_move.mean()*100})).round(1).to_string())
tr.to_parquet(ROOT + "bhav_replay_sized.parquet")
