"""Swing trading on ₹1 lakh: the same signals through cash delivery, 1.5x MTF, and 45-75 day call options.

    uv run python research/bhav/swing.py

Data: NSE F&O bhavcopy 2022-01 .. 2026-12 (daily close of every contract + the underlying's close `und`).
Signals (on daily closes; entries and exits at the NEXT day's close). Bullish -> calls / buy the stock;
bearish mirror images -> puts (cash short-selling overnight isn't possible, so their "cash" row is only the
underlying's move as a reference, not a tradable vehicle):
  index_trend  NIFTY / BANKNIFTY: EMA10 > EMA50; exit on the cross back or a 3-ATR trailing stop.
  momentum     1st session of each month, NIFTY above its 100-day average: the 5 F&O stocks with the best
               6-month return (to 5 days ago) that are above their 50-day average; held until they drop out.
  breakout52   a stock closes at a 52-week high with futures volume >= 1.5x its 20-day average, NIFTY above its
               100-day average; exit on a 3-ATR trailing stop or after 60 sessions.
  index_trend_put / momentum_put (5 weakest, NIFTY below its 100-day average) / breakdown52 (52-week low).
Vehicles:
  cash   the stock / index at `und`; delivery costs 0.25% round trip (index: an ETF, 0.1%).
  mtf    cash at 1.5x, 15%/year interest on the borrowed half.
  opt    option 30-75 days to expiry (closest to 60; the files hold the next two monthlies), ATM or ~5% in the
         money; rolled to a new one when fewer than 15 days remain; must have traded that day. Half-spread 0.3% (index) / 1.5% (stock far month),
         ₹20/order, STT 0.1% on sells, exchange 0.035% + GST, stamp 0.003%, lot sizes by month.
Portfolio: ₹1 lakh. Cash/MTF 5 slots; options 3 slots, whole lots only (a trade is skipped if 1 lot > the slot).
"""
import glob, os
import numpy as np, pandas as pd

R = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
HS = {"index": 0.003, "stock": 0.015}
TAKE = ["date", "sym", "inst", "idx", "expiry", "strike", "cp", "close", "settle", "vol", "und"]


def load():
    cache = R + "swing_panel2.parquet"
    if os.path.exists(cache):
        return pd.read_parquet(cache), pd.read_parquet(R + "swing_opts2.parquet")
    spots, calls = [], []
    for f in sorted(glob.glob(R + "bhav/*.parquet")):
        x = pd.read_parquet(f, columns=TAKE)
        x["date"] = pd.to_datetime(x.date); x["expiry"] = pd.to_datetime(x.expiry)
        fut = x[x.inst == "FUT"].sort_values("expiry")
        s = fut.groupby("sym").agg(und=("und", "first"), front=("close", "first"), fvol=("vol", "sum"),
                                   idx=("idx", "first")).reset_index()
        s["und"] = s.und.fillna(s.front)  # older files carry no underlying price: the front-month future
        s["date"] = x.date.iloc[0]
        spots.append(s[["sym", "und", "fvol", "idx", "date"]])
        x = x.drop(columns="und").merge(s[["sym", "und"]], on="sym", how="left")
        c = x[(x.inst == "OPT")].copy()
        dte = (c.expiry - c.date).dt.days
        c = c[(dte >= 10) & (dte <= 100) & (c.strike >= 0.85 * c.und) & (c.strike <= 1.15 * c.und)]
        calls.append(c[["date", "sym", "expiry", "strike", "cp", "close", "settle", "vol", "und"]])
    p = pd.concat(spots, ignore_index=True); c = pd.concat(calls, ignore_index=True)
    p.to_parquet(cache); c.to_parquet(R + "swing_opts2.parquet")
    return p, c


def atr_pct(px: pd.Series, n=14) -> pd.Series:
    return px.pct_change().abs().rolling(n).mean()


def trail_exit(s, i0, d, max_hold=None, extra=None):
    """d=+1 long: exit when price falls 3 ATR below its best; d=-1 short: rises 3 ATR above its low."""
    a = atr_pct(s)
    best = s.iloc[i0]
    for j in range(i0 + 1, len(s)):
        v = s.iloc[j]
        if np.isnan(v):
            continue
        best = max(best, v) if d > 0 else min(best, v)
        hit = v < best * (1 - 3 * a.iloc[j]) if d > 0 else v > best * (1 + 3 * a.iloc[j])
        if hit or (max_hold and j - i0 >= max_hold) or (extra is not None and extra(j)):
            return j
    return None


def signals(p: pd.DataFrame):
    und = p.pivot(index="date", columns="sym", values="und").sort_index()
    fvol = p.pivot(index="date", columns="sym", values="fvol").reindex(und.index)
    isidx = p.groupby("sym").idx.first()
    dates = und.index
    nifty = und["NIFTY"]
    bull = nifty > nifty.rolling(100).mean()
    out = []
    for sym in ("NIFTY", "BANKNIFTY"):
        s = und[sym].dropna()
        up = (s.ewm(span=10).mean() > s.ewm(span=50).mean()).values
        for d, kind in ((1, "index_trend"), (-1, "index_trend_put")):
            want = up if d > 0 else ~up
            i = 60
            while i < len(s):
                if want[i] and not want[i - 1]:
                    j = trail_exit(s, i, d, extra=lambda k: not want[k])
                    out.append(dict(sym=sym, kind=kind, d=d, sig=s.index[i], exit_sig=s.index[j] if j else None))
                    i = (j or len(s)) + 1
                else:
                    i += 1
    stocks = [c for c in und.columns if not isidx.get(c, False)]
    S = und[stocks]
    mom = S.shift(5) / S.shift(126) - 1
    sma50 = S.rolling(50).mean()
    month_first = [pd.Timestamp(x) for x in pd.Series(dates).groupby([dates.year, dates.month]).first().values]
    for d, kind in ((1, "momentum"), (-1, "momentum_put")):
        held: dict[str, pd.Timestamp] = {}
        for day in month_first:
            ok = bool(bull.get(day, False)) if d > 0 else not bool(bull.get(day, True))
            pick = []
            if ok and day >= dates[130]:
                m = mom.loc[day].where(S.loc[day] > sma50.loc[day] if d > 0 else S.loc[day] < sma50.loc[day]).dropna()
                pick = list((m.sort_values(ascending=d < 0)).index[:5])
            for sym in list(held):
                if sym not in pick:
                    out.append(dict(sym=sym, kind=kind, d=d, sig=held.pop(sym), exit_sig=day))
            for sym in pick:
                held.setdefault(sym, day)
        for sym, d0 in held.items():
            out.append(dict(sym=sym, kind=kind, d=d, sig=d0, exit_sig=None))
    hi52 = S.shift(1).rolling(250, min_periods=240).max()
    lo52 = S.shift(1).rolling(250, min_periods=240).min()
    vr = fvol[stocks] / fvol[stocks].shift(1).rolling(20).mean()
    for d, kind in ((1, "breakout52"), (-1, "breakdown52")):
        hit = ((S > hi52) & bull.values[:, None]) if d > 0 else ((S < lo52) & ~bull.values[:, None])
        hit &= vr >= 1.5
        for sym in stocks:
            s = S[sym]
            nxt = 0
            for i in np.where(hit[sym].values)[0]:
                if i < nxt:
                    continue
                j = trail_exit(s, i, d, max_hold=60)
                out.append(dict(sym=sym, kind=kind, d=d, sig=dates[i], exit_sig=dates[j] if j else None,
                                rank=float(vr[sym].iloc[i])))
                nxt = (j or len(s)) + 1
    return pd.DataFrame(out), und


def fees(buy, sell, lot):
    """₹ fees for one lot round trip on premiums buy/sell (per share)."""
    return 40 * 1.18 + lot * (0.001 * sell + 0.0003503 * (buy + sell) * 1.18 + 0.00003 * buy)


def option_path(opts, d_in, d_out, days, cp, hs, lot, itm):
    """Daily value of ₹1 in 45-75 DTE options from d_in to d_out, rolled at < 20 days left. None if untradeable."""
    if opts is None:
        return None
    o = opts[opts.cp == cp]
    by_day = {d: g for d, g in o[(o.date >= d_in) & (o.date <= d_out)].groupby("date")}

    def pick(d):
        x = by_day.get(d)
        if x is None:
            return None
        dte = (x.expiry - d).dt.days
        x = x[(dte >= 30) & (dte <= 75) & (x.vol > 0) & (x.close > 0)]
        if x.empty:
            return None
        exp = x.loc[((x.expiry - d).dt.days - 60).abs().idxmin(), "expiry"]
        x = x[x.expiry == exp]
        u = x.und.iloc[0]
        target = u * (1.0 if not itm else (0.95 if cp == "CE" else 1.05))
        return x.loc[(x.strike - target).abs().idxmin(), ["expiry", "strike"]].tolist()

    def price(d, key):
        x = by_day.get(d)
        if x is None:
            return None
        x = x[(x.expiry == key[0]) & (x.strike == key[1])]
        if x.empty:
            return None
        v = x.iloc[0]
        return float(v.close if v.vol > 0 and v.close > 0 else v.settle)

    vals, value, cur, buy_px, units = [], 1.0, None, None, 0.0
    for k, d in enumerate(days):
        last = k == len(days) - 1
        if cur is None:
            if last:
                vals.append(value); break
            cur = pick(d)
            if cur is None:
                return None if not vals else None
            mid = price(d, cur)
            buy_px = mid * (1 + hs)
            units = value / (buy_px + fees(mid, 0, lot) / lot / 2)  # entry-side share of fixed fees
            vals.append(units * mid)
            continue
        px = price(d, cur)
        if px is None:
            vals.append(vals[-1]); continue
        if last or (cur[0] - d).days < 15:
            sell = px * (1 - hs)
            value = max(units * (sell - fees(buy_px / (1 + hs), sell, lot) / lot / 2), 0.0)
            vals.append(value)
            cur = None
        else:
            vals.append(units * px)
    return pd.Series(vals, index=days[: len(vals)])


def build_trades(t, und, opts, lots):
    opts_by_sym = {s: g for s, g in opts.groupby("sym")}
    dates = und.index
    pos = {d: i for i, d in enumerate(dates)}
    rows = []
    for r in t.itertuples():
        i_in = pos[r.sig] + 1
        i_out = pos[r.exit_sig] + 1 if r.exit_sig is not None and pd.notna(r.exit_sig) else len(dates) - 1
        i_out = min(i_out, len(dates) - 1)
        if i_in >= len(dates) or i_out <= i_in:
            continue
        d_in, d_out = dates[i_in], dates[i_out]
        s = und[r.sym].loc[d_in:d_out].ffill()
        if s.empty or np.isnan(s.iloc[0]):
            continue  # no price on the entry day
        isidx = r.sym in ("NIFTY", "BANKNIFTY")
        cost = 0.001 if isidx else 0.0025
        cash = 1 + r.d * (s / s.iloc[0] - 1)
        cash.iloc[-1] -= cost
        cash = cash.ffill()
        paths = {"cash": cash}
        if r.d > 0:
            paths["mtf"] = 1 + 1.5 * (cash - 1) - 0.5 * 0.15 * ((s.index - d_in).days / 365)
        lot = lots(r.sym, d_in)
        hs = HS["index" if isidx else "stock"]
        cp = "CE" if r.d > 0 else "PE"
        for itm in (False, True):
            op = option_path(opts_by_sym.get(r.sym), d_in, d_out, s.index, cp, hs, lot, itm)
            if op is not None and len(op) and np.isfinite(op.iloc[-1]):
                paths["opt_itm" if itm else "opt_atm"] = op.ffill().fillna(1.0)
        prem = None
        g = opts_by_sym.get(r.sym)
        if g is not None:
            x = g[(g.date == d_in) & (g.cp == cp) & ((g.expiry - d_in).dt.days.between(30, 75)) & (g.vol > 0)]
            if not x.empty:
                prem = float(x.loc[(x.strike - x.und).abs().idxmin(), "close"]) * lot
        rows.append(dict(sym=r.sym, kind=r.kind, d_in=d_in, d_out=d_out, days=(d_out - d_in).days, lot_cost=prem,
                         rank=getattr(r, "rank", 0.0) if pd.notna(getattr(r, "rank", np.nan)) else 0.0, paths=paths))
    return rows


def portfolio(rows, kind, vehicle, und, slots, start=100_000):
    dates = und.index
    trades = sorted([r for r in rows if r["kind"] == kind and vehicle in r["paths"]], key=lambda r: (r["d_in"], -r["rank"]))
    cash, open_, curve, skipped, k = start, [], [], 0, 0
    for d in dates:
        for o in list(open_):
            if d >= o["r"]["d_out"]:
                cash += o["alloc"] * float(o["path"].iloc[-1]); open_.remove(o)
        while k < len(trades) and trades[k]["d_in"] <= d:
            r = trades[k]; k += 1
            if r["d_in"] != d or len(open_) >= slots:
                continue
            mark = cash + sum(o["alloc"] * float(o["path"].asof(d)) for o in open_)
            alloc = min(mark / slots, cash)
            if vehicle.startswith("opt"):
                if not r["lot_cost"] or r["lot_cost"] > alloc:
                    skipped += 1; continue
                alloc = (alloc // r["lot_cost"]) * r["lot_cost"]
            if alloc <= 0:
                continue
            cash -= alloc
            open_.append(dict(r=r, alloc=alloc, path=r["paths"][vehicle]))
        curve.append(cash + sum(o["alloc"] * float(o["path"].asof(d)) for o in open_))
    return pd.Series(curve, index=dates), skipped


def lot_lookup():
    lt = pd.read_parquet(R + "bhav_lots.parquet")
    lt = lt.dropna(subset=["lot"]); lt["month"] = lt.month.astype(str)
    table = {s: g.set_index("month").lot.sort_index() for s, g in lt.groupby("sym")}
    # Index lots by NSE's revisions (approximate months): not in the table.
    index_lots = {"NIFTY": [("2024-05", 50), ("2024-11", 25), ("2025-12", 75), ("9999", 65)],
                  "BANKNIFTY": [("2023-07", 25), ("2024-11", 15), ("9999", 30)]}

    def get(sym, d):
        m = d.strftime("%Y-%m")
        if sym in index_lots:
            return float(next(l for until, l in index_lots[sym] if m < until))
        t = table.get(sym)
        if t is None or t.empty:
            return np.nan
        before = t[t.index <= m]
        return float(before.iloc[-1] if len(before) else t.iloc[0])  # nearest known month
    return get


KINDS = ("index_trend", "index_trend_put", "momentum", "momentum_put", "breakout52", "breakdown52")


def main():
    p, opts = load()
    t, und = signals(p)
    print("signals:", t.groupby("kind").size().to_dict(), flush=True)
    rows = build_trades(t, und, opts, lot_lookup())
    pd.to_pickle(rows, R + "swing_rows2.pkl")
    report(rows, und)


def report(rows, und):
    pd.set_option("display.width", 230)
    out = []
    for kind in KINDS:
        for v in ("cash", "mtf", "opt_atm", "opt_itm"):
            rs = [r for r in rows if r["kind"] == kind and v in r["paths"]]
            if not rs:
                continue
            rs = [r for r in rs if np.isfinite(float(r["paths"][v].iloc[-1]))]
            ret = pd.Series([float(r["paths"][v].iloc[-1]) - 1 for r in rs])
            q = pd.Series(ret.values, index=[r["d_in"].to_period("Q") for r in rs]).groupby(level=0).mean()
            yrs = pd.Series(ret.values, index=[r["d_in"].year for r in rs]).groupby(level=0).mean()
            out.append(dict(signal=kind, vehicle=v if (v != "cash" or not kind.endswith(("_put", "down52"))) else "underlying*",
                            trades=len(rs), avg=round(100 * ret.mean(), 1), median=round(100 * ret.median(), 1),
                            win=round(100 * (ret > 0).mean()),
                            t=round(q.mean() / q.std(ddof=1) * np.sqrt(len(q)), 2) if len(q) > 2 else None,
                            hold=round(np.mean([r["days"] for r in rs])), **{str(y): round(100 * v_) for y, v_ in yrs.items()}))
    print("\nPER TRADE, % on the money put in (*puts: the underlying's fall, for reference only)")
    print(pd.DataFrame(out).to_string(index=False))
    print("\nPORTFOLIO: ₹1,00,000, from the first signal of each strategy to 2026-12-18")
    nifty = und["NIFTY"].dropna()
    out = []
    for kind in KINDS:
        vehicles = (("opt_atm", 3), ("opt_itm", 3)) if kind.endswith(("_put", "down52")) else (("cash", 5), ("mtf", 5), ("opt_atm", 3), ("opt_itm", 3))
        for v, slots in vehicles:
            if kind.startswith("index_trend"):
                slots = 2
            curve, skipped = portfolio(rows, kind, v, und, slots)
            firsts = [r["d_in"] for r in rows if r["kind"] == kind]
            if not firsts:
                continue
            curve = curve[curve.index >= min(firsts)]
            yrs = (curve.index[-1] - curve.index[0]).days / 365.25
            bh = nifty[nifty.index >= min(firsts)]
            out.append(dict(signal=kind, vehicle=v, final=round(curve.iloc[-1]),
                            cagr=round(100 * ((max(curve.iloc[-1], 1) / 1e5) ** (1 / yrs) - 1), 1),
                            max_dd=round(100 * (curve / curve.cummax() - 1).min(), 1), skipped=skipped,
                            nifty_final=round(1e5 * bh.iloc[-1] / bh.iloc[0]),
                            nifty_dd=round(100 * (bh / bh.cummax() - 1).min(), 1),
                            **{str(y): round(100 * (c.iloc[-1] / c.iloc[0] - 1)) for y, c in curve.groupby(curve.index.year)}))
    print(pd.DataFrame(out).to_string(index=False))


if __name__ == "__main__":
    main()
