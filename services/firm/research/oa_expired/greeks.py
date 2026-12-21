"""Chart trend + option-chain confirmation (OI, PCR, IV, straddle) on real NIFTY minute data, 2022-2026.

    uv run python research/oa_expired/greeks.py

Chain features at the entry minute, from the ATM±5 weekly strikes (OpenAlgo /expiredhistory, 1m OI/IV/prices):
  oi_flow     put OI added minus call OI added over the last 30 min (same strikes at both times), / total OI.
              > 0 = writers selling puts (support) = bullish.
  oi_day      the same since 09:30.
  pcr_chg     change of the put/call OI ratio over the last 30 min.
  iv_chg      ATM implied volatility now minus 30 min ago (rising IV pays option buyers).
  iv_rv       ATM IV / 20-day realised volatility (below 1 = cheap options).
  straddle    ATM straddle now / 30 min ago (rising = the market is starting to move).
A feature "confirms" a CE trade when it points up (oi_flow, oi_day, pcr_chg > 0) and a PE trade when it points down;
iv_chg, iv_rv, straddle are direction-free. Part 1: the #24 chart signals split by confirmation.
Part 2: chain-only direction at 10:30/11:30/13:00 (side = sign of oi_flow / oi_day / pcr_chg), hold to 15:15.
"""
import os, sys
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(__file__))
import intraday as I, pa
from panel import ROOT, day_frames


def chain_frame(bars):
    """Per minute: dict-like access to per-strike OI by side, ATM IV, straddle."""
    x = bars.reset_index()
    oi = x.pivot_table(index="t", columns=["side", "strike"], values="oi", aggfunc="last")
    px = x.pivot_table(index="t", columns=["side", "strike"], values="close", aggfunc="last")
    iv = x.pivot_table(index="t", columns=["side", "strike"], values="iv", aggfunc="last")
    return oi, px, iv


def features(oi, px, iv, spot, t, rv):
    def at(df, tt):
        s = df.loc[:tt]
        return s.iloc[-1] if len(s) else None
    now, ago = at(oi, t), at(oi, t - pd.Timedelta(minutes=30))
    open_ = at(oi, t.normalize() + pd.Timedelta(hours=9, minutes=30))
    s_now = spot.asof(t)
    if now is None or ago is None or open_ is None:
        return None
    strikes = sorted({k for _, k in now.dropna().index})
    k_atm = min(strikes, key=lambda k: abs(k - s_now))
    near = [k for k in strikes if abs(k - k_atm) <= 250]

    def flow(a, b):
        d = {}
        for side in ("CE", "PE"):
            cols = [(side, k) for k in near if (side, k) in a.index and (side, k) in b.index]
            d[side] = float(np.nansum(a[cols].values - b[cols].values)), float(np.nansum(a[cols].values))
        tot = d["CE"][1] + d["PE"][1]
        return (d["PE"][0] - d["CE"][0]) / tot if tot > 0 else np.nan

    def pcr(a):
        ce = np.nansum([a.get(("CE", k), np.nan) for k in near]); pe = np.nansum([a.get(("PE", k), np.nan) for k in near])
        return pe / ce if ce > 0 else np.nan

    def atm_iv(tt):
        r = at(iv, tt)
        if r is None: return np.nan
        v = [r.get((s, k_atm), np.nan) for s in ("CE", "PE")]
        v = [x for x in v if x == x and x > 0]
        return np.mean(v) if v else np.nan

    def strad(tt):
        r = at(px, tt)
        if r is None: return np.nan
        return r.get(("CE", k_atm), np.nan) + r.get(("PE", k_atm), np.nan)

    ivn = atm_iv(t)
    return dict(oi_flow=flow(now, ago), oi_day=flow(now, open_), pcr_chg=pcr(now) - pcr(ago),
                iv_chg=ivn - atm_iv(t - pd.Timedelta(minutes=30)), iv_rv=ivn / rv if rv else np.nan,
                straddle=strad(t) / strad(t - pd.Timedelta(minutes=30)))


def main():
    idx = pd.read_parquet(ROOT + "idx1m_NIFTY.parquet"); idx.index = idx.index.tz_localize(None)
    daily = idx.close.resample("1D").last().dropna()
    rv20 = (np.log(daily).diff().rolling(20).std() * np.sqrt(252) * 100).shift(1)
    rv20.index = rv20.index.date
    bh = pd.read_parquet(ROOT + "bhav_nifty_opt.parquet", columns=["expiry"]); exps = set(pd.to_datetime(bh.expiry.unique()).date)
    days = list(day_frames())
    vol = pd.concat([b.groupby(level=0).volume.sum() for _, _, b in days]).sort_index()
    B = {tf: dict(tuple(pa.tf_bars(idx, vol, tf).groupby("d"))) for tf in (5, 15)}
    rows = []
    for n, (d, _, bars) in enumerate(days):
        spot = idx.close[idx.index.date == d]
        if len(spot) < 300: continue
        exp = d in exps
        end_t = pd.Timestamp(d) + pd.Timedelta(hours=15, minutes=25 if exp else 15)
        oi, px, iv = chain_frame(bars)
        rv = rv20.get(d, np.nan)
        sig = [(f"{nm}_{tf}m", t, s, st) for tf in (5, 15) if (b := B[tf].get(d)) is not None and len(b) >= 10
               for nm, t, s, st in pa.day_signals(b, spot)]
        for hh, mm in ((10, 30), (11, 30), (13, 0)):
            t = pd.Timestamp(d) + pd.Timedelta(hours=hh, minutes=mm)
            sig.append((f"CHAIN@{hh}:{mm:02d}", t, None, None))
        for name, t_in, side, stop in sig:
            f = features(oi, px, iv, spot, t_in - pd.Timedelta(minutes=1), rv)
            if f is None: continue
            s_now = spot.asof(t_in - pd.Timedelta(minutes=1))
            sides = [side] if side else ["CE", "PE"]
            for sd in sides:
                opt = I.contract(bars, s_now, sd, t_in)
                if opt is None: continue
                st = stop if stop is not None else s_now * (1 - 0.004 if sd == "CE" else 1 + 0.004)
                r = pa.sim(opt, spot, t_in, sd, st, end_t)
                if r:
                    rows.append(dict(date=d, sig=name, side=sd, expiry=exp, ret_2R=r["2R"], ret_hold=r["hold"], **f))
        if n % 200 == 0: print(d, len(rows), flush=True)
    t = pd.DataFrame(rows); t.to_parquet(ROOT + "oa_greeks.parquet")
    report(t)


def report(t):
    t = t.copy(); t["y"] = pd.to_datetime(t.date).dt.year
    sgn = np.where(t.side == "CE", 1, -1)
    for f in ("oi_flow", "oi_day", "pcr_chg"):
        t[f + "_ok"] = np.sign(t[f]) * sgn > 0
    t["iv_up"] = t.iv_chg > 0; t["iv_cheap"] = t.iv_rv < 1; t["straddle_up"] = t.straddle > 1.0
    t["all3_ok"] = t.oi_flow_ok & t.pcr_chg_ok & t.oi_day_ok
    pd.set_option("display.width", 230)
    ch = t[~t.sig.str.startswith("CHAIN")]
    print(f"\nPART 1: chart signals ({len(ch)} trades) split by chain confirmation. Net % per trade; t by quarter.")
    out = []
    for f in ("oi_flow_ok", "oi_day_ok", "pcr_chg_ok", "all3_ok", "iv_up", "iv_cheap", "straddle_up"):
        for v in (True, False):
            g = ch[ch[f] == v]
            for ex in ("ret_2R", "ret_hold"):
                q = g.groupby(pd.to_datetime(g.date).dt.to_period("Q"))[ex].mean()
                out.append(dict(filter=f, value=v, exit=ex[4:], n=len(g), net=round(100 * g[ex].mean(), 1), t=round(I.tstat(q), 2),
                                y2026=round(100 * g[g.y == 2026][ex].mean(), 1)))
    print(pd.DataFrame(out).to_string(index=False))
    print("\nPART 2: chain-only direction (CE if the feature points up, else PE), hold to 15:15")
    out = []
    c = t[t.sig.str.startswith("CHAIN")]
    for (s, f), _ in pd.DataFrame(index=pd.MultiIndex.from_product([sorted(c.sig.unique()), ["oi_flow", "oi_day", "pcr_chg"]])).groupby(level=[0, 1]):
        g = c[(c.sig == s) & c[f + "_ok"]]
        acc = None
        q = g.groupby(pd.to_datetime(g.date).dt.to_period("Q")).ret_hold.mean()
        out.append(dict(time=s, feature=f, days=len(g), net=round(100 * g.ret_hold.mean(), 1), t=round(I.tstat(q), 2),
                        won=round(100 * (g.ret_hold > 0).mean()), y2026=round(100 * g[g.y == 2026].ret_hold.mean(), 1)))
    print(pd.DataFrame(out).to_string(index=False))


if __name__ == "__main__":
    main()
