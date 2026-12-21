"""Defined-risk NIFTY option selling at real NSE prices (daily bhavcopy closes, settlement at expiry).

Structures, strikes set from the day's ATM straddle (EM = expected move):
  IC_k{k}_w{w}: short put/call at F -/+ k*EM, long wings w*EM further out
  IF_w{w}:      short ATM straddle, long wings at -/+ w*EM
Entry at the close D sessions before expiry (weeklies: D 1..4; monthlies: D 5, 10, 20). Hold to expiry
(settlement price), or stop when the position's close-to-close loss reaches 2x the credit (daily check).
Costs: half-spread max(0.5%, 0.25 pt) per leg per trade side, ₹20/order, STT 0.1% on sold premium (0.125% of
intrinsic on exercised long legs), exchange 0.035% + 18% GST, stamp. Money per lot at 75 units.
Dev 2022-2025; HOLDOUT=1 adds 2026.
"""
import glob, math, os
import numpy as np, pandas as pd
ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
LOT = 75

def tstat(x):
    x = np.asarray(x, float); x = x[~np.isnan(x)]
    return x.mean() / x.std(ddof=1) * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else 0.0

def hs(px):
    return np.maximum(0.005 * px, 0.25)

def load():
    p = ROOT + "bhav_nifty_opt.parquet"
    if os.path.exists(p):
        return pd.read_parquet(p)
    rows = []
    for f in sorted(glob.glob(ROOT + "bhav/*.parquet")):
        x = pd.read_parquet(f, columns=["date", "sym", "inst", "expiry", "strike", "cp", "close", "settle", "vol"])
        rows.append(x[(x.sym == "NIFTY") & (x.inst == "OPT")])
    o = pd.concat(rows); o["date"] = pd.to_datetime(o.date); o["expiry"] = pd.to_datetime(o.expiry)
    o.to_parquet(p); return o

def main():
    o = load()
    years = [2022, 2023, 2024, 2025] + ([2026] if os.environ.get("HOLDOUT") else [])
    days = sorted(o.date.unique()); kpos = {d: i for i, d in enumerate(days)}
    px = o.set_index(["date", "expiry", "strike", "cp"])
    close = px.close; settle = px.settle; vol = px.vol
    exps = sorted(o.expiry.unique())
    monthly = {e for e in exps if not any((x > e) and (x.month == e.month) and (x.year == e.year) for x in exps)}
    structs = [("IC", k, w) for k in (0.5, 1.0, 1.5) for w in (0.5, 1.0)] + [("IF", 0, w) for w in (1.0, 1.5, 2.0)]
    trades = []
    for e in exps:
        if e not in kpos: continue                      # expiry day not in data
        ke = kpos[e]
        Ds = (1, 2, 3, 4) + ((5, 10, 20) if e in monthly else ())
        for D in Ds:
            if ke - D < 0: continue
            d0 = days[ke - D]
            if (e - d0).days > 40: continue
            ch = o[(o.date == d0) & (o.expiry == e)]
            if ch.empty: continue
            pv = ch.pivot_table(index="strike", columns="cp", values="close").dropna()
            if len(pv) < 10: continue
            ks = pv.index.values
            katm = ks[np.argmin(np.abs(pv.CE - pv.PE).values)]
            F = katm + pv.CE[katm] - pv.PE[katm]
            katm = ks[np.argmin(np.abs(ks - F))]
            EM = pv.CE[katm] + pv.PE[katm]
            snap = lambda x: ks[np.argmin(np.abs(ks - x))]
            for kind, k, w in structs:
                if kind == "IC":
                    sp, sc = snap(F - k * EM), snap(F + k * EM)
                else:
                    sp = sc = katm
                lp, lc = snap(sp - w * EM), snap(sc + w * EM)
                if lp >= sp or lc <= sc: continue
                legs = [(sp, "PE", -1), (sc, "CE", -1), (lp, "PE", 1), (lc, "CE", 1)]
                try:
                    p0 = [close[(d0, e, K, cp)] for K, cp, _ in legs]
                    if vol[(d0, e, sp, "PE")] <= 0 or vol[(d0, e, sc, "CE")] <= 0: continue
                except KeyError:
                    continue
                credit = sum(-s * p for (_, _, s), p in zip(legs, p0))
                if credit <= 0: continue
                width = max(sp - lp, lc - sc)
                cost_in = sum(hs(p) for p in p0)
                for stop in (None, 2.0):
                    exit_vals, reason = None, "expiry"
                    if stop and D >= 2:
                        for j in range(ke - D + 1, ke):
                            dj = days[j]
                            try:
                                pj = [close[(dj, e, K, cp)] for K, cp, _ in legs]
                            except KeyError:
                                continue
                            val = sum(-s * p for (_, _, s), p in zip(legs, pj))   # cost to buy back
                            if val - credit >= stop * credit:
                                exit_vals, reason = pj, "stop"; break
                    if exit_vals is None:
                        try:
                            S = settle[(e, e, legs[0][0], legs[0][1])]     # on expiry day "settle" = index settlement
                            exit_vals = [max(S - K, 0.0) if cp == "CE" else max(K - S, 0.0) for K, cp, _ in legs]
                        except KeyError:
                            continue
                    back = sum(-s * p for (_, _, s), p in zip(legs, exit_vals))
                    cost_out = sum(hs(p) for p in exit_vals) if reason == "stop" else 0.0
                    gross_pts = credit - back
                    sold_prem = sum(p for (_, _, s), p in zip(legs, p0) if s < 0) + (sum(p for (_, _, s), p in zip(legs, exit_vals) if s < 0) * 0 if reason == "expiry" else sum(p for (_, _, s), p in zip(legs, exit_vals) if s > 0))
                    turnover = sum(p0) + (sum(exit_vals) if reason == "stop" else 0)
                    stt = 0.001 * sold_prem + (0.00125 * sum(p for (_, _, s), p in zip(legs, exit_vals) if s > 0) if reason == "expiry" else 0)
                    exch = 0.0003503 * turnover
                    orders = 4 * (2 if reason == "stop" else 1)
                    charges_rs = orders * 20 * 1.18 + (stt + exch * 1.18 + 0.00003 * sum(p for (_, _, s), p in zip(legs, p0) if s > 0)) * LOT
                    net_rs = (gross_pts - cost_in - cost_out) * LOT - charges_rs
                    risk_rs = (width - credit) * LOT
                    trades.append(dict(expiry=e, entry=d0, D=D, monthly=e in monthly, struct=f"{kind}_k{k}_w{w}" if kind == "IC" else f"IF_w{w}",
                                       stop="2x" if stop else "none", EM=EM, F=F, credit=credit, width=width, gross=gross_pts * LOT,
                                       net=net_rs, risk=risk_rs, ror=net_rs / risk_rs if risk_rs > 0 else np.nan, reason=reason))
    t = pd.DataFrame(trades)
    t.to_parquet(ROOT + "bhav_sell_nifty.parquet")
    t = t[t.expiry.dt.year.isin(years)]
    t = t[~((t.stop == "2x") & (t.D == 1))]
    out = []
    for (D, s, st), g in t.groupby(["D", "struct", "stop"]):
        g = g.sort_values("expiry")
        eq = g.net.cumsum(); dd = (eq - eq.cummax()).min()
        out.append(dict(D=D, struct=s, stop=st, n=len(g), win=round((g.net > 0).mean() * 100), avg_rs=round(g.net.mean()),
                        t=round(tstat(g.net), 2), ror=round(g.ror.mean() * 100, 1), worst=round(g.net.min()), maxdd=round(dd),
                        risk=round(g.risk.median()), **{f"y{y}": round(v.net.sum()) for y, v in g.groupby(g.expiry.dt.year)}))
    r = pd.DataFrame(out).sort_values("t", ascending=False)
    pd.set_option("display.width", 300); pd.set_option("display.max_rows", 300)
    print(r.to_string(index=False))
    print(f"\ntests {len(r)}; Bonferroni |t| > {3.4 if len(r) > 100 else 3.2}")

if __name__ == "__main__":
    main()
