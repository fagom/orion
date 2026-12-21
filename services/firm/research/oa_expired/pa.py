"""Classic price-action entries for NIFTY option buying, on real candles and real option prices.

    uv run python research/oa_expired/pa.py

Candles: real NIFTY 1m OHLC (OpenAlgo /history) resampled to 5m / 15m. Volume: all traded NIFTY weekly options
(ATM±5, CE+PE) in that bar, divided by the median volume of the same time slot over the previous 20 days.
Patterns (signal at bar close, 09:45-14:30, max 2 per pattern per day):
  doji_reversal   doji (body<=10% of range, range>=0.5 ATR) at the day's high/low after a move; enter on a break of it
  doji_trend      doji on a pullback to a rising/falling EMA20; enter on a break in the trend's direction
  pin_bar         hammer at the day's low / shooting star at the day's high; enter on a break of it
  engulfing       bullish/bearish engulfing at the day's low/high; enter at once
  big_bar_volume  range>=2 ATR, volume>=2x normal, close in the outer quarter; enter at once, same direction
  big_bar_fade    the same bar, when the next bar closes back past its midpoint; enter against it
  volume_reject   volume>=2x with a long wick (>=50%) at the day's high/low; enter on a break against the wick
  inside_break    inside bar in a trend (EMA20 slope); enter on a break in the trend's direction
  volume_spike    volume>=3x normal, enter in the bar's direction
Trade: buy the ATM nearest-expiry CE/PE at the next minute's open. Stop: spot through the pattern's other side.
Exits on spot: 1R, 2R, 3R targets, or hold to 15:15 (15:25 on expiry day). Real costs (0.15% half-spread etc).
Control: the same minute, the same stop distance, a random side. Dev 2022-2025, holdout 2026.
"""
import os, sys
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(__file__))
import intraday as I
from panel import ROOT, day_frames

RNG = np.random.default_rng(11)
EXITS = {"1R": 1.0, "2R": 2.0, "3R": 3.0, "hold": None}


def tf_bars(idx, vol, tf):
    agg = dict(o=("open", "first"), h=("high", "max"), l=("low", "min"), c=("close", "last"))
    b = idx.resample(f"{tf}min", label="left", closed="left", origin="start_day", offset="15min").agg(**agg).dropna()
    b["v"] = vol.resample(f"{tf}min", label="left", closed="left", origin="start_day", offset="15min").sum().reindex(b.index).fillna(0)
    b["slot"] = b.index.time
    b["d"] = b.index.date
    norm = b.groupby("slot").v.transform(lambda s: s.shift(1).rolling(20, min_periods=5).median())
    b["rv"] = b.v / norm
    tr = pd.concat([b.h - b.l, (b.h - b.c.shift()).abs(), (b.l - b.c.shift()).abs()], axis=1).max(axis=1)
    b["atr"] = tr.rolling(14).mean().shift(1)
    b["ema"] = b.c.ewm(span=20, adjust=False).mean()
    b["end"] = b.index + pd.Timedelta(minutes=tf)  # signal known at bar end
    return b


def day_signals(b, spot):
    """b: one day's TF bars. Returns [(pattern, entry trigger time, side, stop level, trigger level or None)]."""
    out, cnt = [], {}
    rng = (b.h - b.l).values; body = (b.c - b.o).abs().values
    o, h, l, c, v, atr, ema = (b[k].values for k in ("o", "h", "l", "c", "rv", "atr", "ema"))
    dayhi = b.h.cummax().values; daylo = b.l.cummin().values
    ends = b.end.tolist()
    t0 = ends[0].normalize()
    for i in range(3, len(b) - 1):
        te = ends[i]
        if not (t0 + pd.Timedelta(hours=9, minutes=45) <= te <= t0 + pd.Timedelta(hours=14, minutes=30)) or not atr[i] > 0:
            continue
        r = rng[i]
        if r <= 0:
            continue
        up_wick = h[i] - max(o[i], c[i]); dn_wick = min(o[i], c[i]) - l[i]
        at_hi = h[i] >= dayhi[i] - 0.1 * atr[i]; at_lo = l[i] <= daylo[i] + 0.1 * atr[i]
        trend_up = ema[i] > ema[i - 3] and c[i] > ema[i]; trend_dn = ema[i] < ema[i - 3] and c[i] < ema[i]
        sig = []
        if body[i] <= 0.1 * r and r >= 0.5 * atr[i]:
            if at_hi and c[i - 1] > c[i - 3]: sig.append(("doji_reversal", "PE", h[i], l[i]))
            if at_lo and c[i - 1] < c[i - 3]: sig.append(("doji_reversal", "CE", l[i], h[i]))
            if trend_up and l[i] <= ema[i] + 0.2 * atr[i]: sig.append(("doji_trend", "CE", l[i], h[i]))
            if trend_dn and h[i] >= ema[i] - 0.2 * atr[i]: sig.append(("doji_trend", "PE", h[i], l[i]))
        if r >= 0.7 * atr[i] and body[i] <= 0.35 * r:
            if dn_wick >= 0.6 * r and at_lo: sig.append(("pin_bar", "CE", l[i], h[i]))
            if up_wick >= 0.6 * r and at_hi: sig.append(("pin_bar", "PE", h[i], l[i]))
        pb = abs(c[i - 1] - o[i - 1])
        if c[i] > o[i] and c[i - 1] < o[i - 1] and c[i] >= o[i - 1] and o[i] <= c[i - 1] and body[i] >= pb and \
                min(l[i], l[i - 1]) <= daylo[i] + 0.2 * atr[i]:
            sig.append(("engulfing", "CE", min(l[i], l[i - 1]), None))
        if c[i] < o[i] and c[i - 1] > o[i - 1] and c[i] <= o[i - 1] and o[i] >= c[i - 1] and body[i] >= pb and \
                max(h[i], h[i - 1]) >= dayhi[i] - 0.2 * atr[i]:
            sig.append(("engulfing", "PE", max(h[i], h[i - 1]), None))
        big = r >= 2 * atr[i] and v[i] >= 2
        if big and c[i] >= l[i] + 0.75 * r: sig.append(("big_bar_volume", "CE", l[i], None))
        if big and c[i] <= l[i] + 0.25 * r: sig.append(("big_bar_volume", "PE", h[i], None))
        if i >= 4:
            j = i - 1; rj = rng[j]
            if rj >= 2 * atr[j] and v[j] >= 2:
                mid = (h[j] + l[j]) / 2
                if c[j] >= l[j] + 0.75 * rj and c[i] < mid: sig.append(("big_bar_fade", "PE", max(h[j], h[i]), None))
                if c[j] <= l[j] + 0.25 * rj and c[i] > mid: sig.append(("big_bar_fade", "CE", min(l[j], l[i]), None))
        if v[i] >= 2:
            if up_wick >= 0.5 * r and at_hi: sig.append(("volume_reject", "PE", h[i], l[i]))
            if dn_wick >= 0.5 * r and at_lo: sig.append(("volume_reject", "CE", l[i], h[i]))
        if h[i] < h[i - 1] and l[i] > l[i - 1]:
            if trend_up: sig.append(("inside_break", "CE", l[i], h[i]))
            if trend_dn: sig.append(("inside_break", "PE", h[i], l[i]))
        if v[i] >= 3 and r >= 0.5 * atr[i]:
            sig.append(("volume_spike", "CE" if c[i] > o[i] else "PE", l[i] if c[i] > o[i] else h[i], None))
        for name, side, stop, trig in sig:
            if cnt.get(name, 0) >= 2:
                continue
            if trig is None:
                t_in = te
            else:  # wait up to 3 bars for the break
                w = spot[(spot.index >= te) & (spot.index < te + 3 * (ends[1] - ends[0]))]
                hit = w[w > trig] if side == "CE" else w[w < trig]
                if hit.empty:
                    continue
                t_in = hit.index[0] + pd.Timedelta(minutes=1)
            entry = spot.asof(t_in - pd.Timedelta(minutes=1))
            if (side == "CE" and entry <= stop) or (side == "PE" and entry >= stop):
                continue
            out.append((name, t_in, side, stop)); cnt[name] = cnt.get(name, 0) + 1
    return out


def sim(opt, spot, t_in, side, stop, end_t):
    """Spot-based stop/targets; option marked at the minute's close. Returns {exit: net return}."""
    o = opt[(opt.index >= t_in) & (opt.index <= end_t)]
    if o.empty or o.index[0] - t_in > pd.Timedelta(minutes=2) or not o.open.iloc[0] >= 2:
        return None
    e = o.open.iloc[0]
    sp = spot.reindex(o.index).ffill().values
    s0 = spot.asof(o.index[0]); R = abs(s0 - stop)
    if R <= 0:
        return None
    sgn = 1 if side == "CE" else -1
    move = sgn * (sp - s0) / R  # R multiples on spot
    closes = o.close.values
    res = {}
    stop_i = np.argmax(move <= -1) if (move <= -1).any() else None
    for k, tgt in EXITS.items():
        tgt_i = np.argmax(move >= tgt) if tgt is not None and (move >= tgt).any() else None
        cands = [x for x in (stop_i, tgt_i) if x is not None]
        i = min(cands) if cands else len(closes) - 1
        res[k] = I.ret(e, closes[i])
    return res


def main():
    idx = pd.read_parquet(ROOT + "idx1m_NIFTY.parquet")
    idx.index = idx.index.tz_localize(None)
    bh = pd.read_parquet(ROOT + "bhav_nifty_opt.parquet", columns=["expiry"])
    expiries = set(pd.to_datetime(bh.expiry.unique()).date)
    days = list(day_frames())
    vol = pd.concat([bars.groupby(level=0).volume.sum() for _, _, bars in days]).sort_index()
    B = {tf: tf_bars(idx, vol, tf) for tf in (5, 15)}
    G = {tf: dict(tuple(b.groupby("d"))) for tf, b in B.items()}
    rows = []
    for n, (d, _, bars) in enumerate(days):
        spot = idx.close[idx.index.date == d]
        if len(spot) < 300:
            continue
        exp = d in expiries
        end_t = pd.Timestamp(d) + pd.Timedelta(hours=15, minutes=25 if exp else 15)
        for tf in (5, 15):
            b = G[tf].get(d)
            if b is None or len(b) < 10:
                continue
            for name, t_in, side, stop in day_signals(b, spot):
                s_now = spot.asof(t_in - pd.Timedelta(minutes=1))
                for kind, sd in (("signal", side), ("random", RNG.choice(["CE", "PE"]))):
                    st = stop if sd == side else s_now + (s_now - stop)  # same distance on the other side
                    opt = I.contract(bars, s_now, sd, t_in)
                    if opt is None:
                        continue
                    r = sim(opt, spot, t_in, sd, st, end_t)
                    if r:
                        for ex, v in r.items():
                            rows.append(dict(date=d, tf=tf, pattern=name, kind=kind, exit=ex, expiry=exp, ret=v))
        if n % 200 == 0:
            print(d, len(rows), flush=True)
    t = pd.DataFrame(rows)
    t.to_parquet(ROOT + "oa_pa_trades.parquet")
    report(t)


def report(t):
    t = t.copy(); t["y"] = pd.to_datetime(t.date).dt.year
    out = []
    for (tf, p, ex), g in t.groupby(["tf", "pattern", "exit"]):
        s, r = g[g.kind == "signal"], g[g.kind == "random"]
        dev, ho = s[s.y < 2026], s[s.y == 2026]
        q = dev.groupby(pd.to_datetime(dev.date).dt.to_period("Q")).ret.mean()
        out.append(dict(tf=tf, pattern=p, exit=ex, n=len(dev), net=round(100 * dev.ret.mean(), 1),
                        random=round(100 * r[r.y < 2026].ret.mean(), 1), t_q=round(I.tstat(q), 2),
                        win=round(100 * (dev.ret > 0).mean()), trim2=round(100 * dev[dev.ret < dev.ret.quantile(.98)].ret.mean(), 1),
                        normal=round(100 * dev[~dev.expiry].ret.mean(), 1), expiry=round(100 * dev[dev.expiry].ret.mean(), 1),
                        **{f"y{y}": round(100 * g2.ret.mean()) for y, g2 in s.groupby("y")}, n26=len(ho)))
    o = pd.DataFrame(out).sort_values("t_q", ascending=False)
    pd.set_option("display.width", 260); pd.set_option("display.max_rows", 200)
    print(f"\n{len(o)} tests. Bonferroni bar t >= {3.2 if len(o) > 50 else 3.0}")
    print(o.to_string(index=False))


if __name__ == "__main__":
    main()
