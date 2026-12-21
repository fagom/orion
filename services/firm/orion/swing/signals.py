"""Post-results drift: find stocks whose results just landed, and the side to buy.

Day A+1 is a results-digested day when the ATM implied volatility of a stock's monthly expiry (the same
expiry on both days) has fallen by at least `iv_crush_pct` from day A's close. The reaction is the near
future's move from A's close to A+1's close in units of its daily volatility (20 sessions to A). A reaction
of at least `min_abs_z` signals: buy the ATM CE (up) or PE (down) of that expiry at the next session's open,
hold `hold_sessions` sessions. Everything used is known at A+1's close.

Research (research/bhav/, real NSE prices 2022-2026, 2026 held out): about +9% net per trade, positive in
4 of 5 years, profit from a minority of large winners (median trade about -5%).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

R = 0.065


def _ncdf(x: np.ndarray) -> np.ndarray:
    return 0.5 * (1 + np.vectorize(math.erf)(np.asarray(x, float) / math.sqrt(2)))


def b76_straddle(F, K, T, iv):
    F, K, T, iv = (np.asarray(v, float) for v in (F, K, T, iv))
    sd = iv * np.sqrt(T)
    d1 = (np.log(F / K) + sd * sd / 2) / sd
    d2 = d1 - sd
    c = F * _ncdf(d1) - K * _ncdf(d2)
    p = K * _ncdf(-d2) - F * _ncdf(-d1)
    return np.exp(-R * T) * (c + p)


def implied_vol(price, F, K, T) -> np.ndarray:
    """IV of an ATM straddle (Black-76 on the future), by bisection. NaN when out of range."""
    price, F, K, T = (np.asarray(v, float) for v in (price, F, K, T))
    lo, hi = np.full(price.shape, 0.01), np.full(price.shape, 3.0)
    for _ in range(40):
        mid = (lo + hi) / 2
        below = b76_straddle(F, K, T, mid) < price
        lo, hi = np.where(below, mid, lo), np.where(below, hi, mid)
    out = (lo + hi) / 2
    return np.where((out > 0.011) & (out < 2.99), out, np.nan)


def atm_rows(day: pd.DataFrame, min_dte: int = 18) -> pd.DataFrame:
    """Per stock on one bhavcopy day: near future, the nearest expiry with >= `min_dte` days, its ATM strike
    (both legs listed), CE/PE prices, the straddle's IV, option volumes (whole expiry, ATM strike) and the lot."""
    if day.empty:
        return pd.DataFrame()
    d = day["date"].iloc[0]
    x = day[~day.idx.astype(bool)].copy()
    if "lot" not in x.columns:
        x["lot"] = np.nan
    x["px"] = np.where(x.vol > 0, x.close, x.settle)
    fut = x[x.inst == "FUT"].sort_values("expiry").groupby("sym").px.first().rename("F")
    o = x[(x.inst == "OPT")].copy()
    o["dte"] = (pd.to_datetime(o.expiry) - pd.Timestamp(d)).dt.days
    o = o[o.dte >= min_dte]
    if o.empty:
        return pd.DataFrame()
    o = o[o.expiry == o.groupby("sym").expiry.transform("min")].join(fut, on="sym")
    chain_vol = o.groupby("sym").vol.sum().rename("chain_vol")
    legs = o.pivot_table(index=["sym", "strike"], columns="cp", values="px", aggfunc="first")
    if not {"CE", "PE"} <= set(legs.columns):
        return pd.DataFrame()
    legs = legs.dropna(subset=["CE", "PE"]).reset_index()
    meta = o.groupby("sym").agg(F=("F", "first"), exp=("expiry", "first"))
    legs = legs.join(meta, on="sym")
    legs["dist"] = (legs.strike / legs.F - 1).abs()
    atm = legs.sort_values("dist").groupby("sym").head(1).set_index("sym")
    lots = o[o.cp == "CE"].set_index(["sym", "strike"]).lot
    vols = o.groupby(["sym", "strike"]).vol.sum()
    atm["lot"] = [lots.get((s, k), np.nan) for s, k in zip(atm.index, atm.strike)]
    atm["atm_vol"] = [vols.get((s, k), 0.0) for s, k in zip(atm.index, atm.strike)]
    atm = atm.join(chain_vol)
    T = ((pd.to_datetime(atm.exp) - pd.Timestamp(d)).dt.days.clip(lower=1)) / 365
    atm["iv"] = implied_vol((atm.CE + atm.PE).values, atm.F.values, atm.strike.values, T.values)
    atm = atm.rename(columns={"CE": "ce", "PE": "pe"}).reset_index()
    atm.insert(1, "date", d)
    return atm[["sym", "date", "F", "exp", "strike", "ce", "pe", "iv", "chain_vol", "atm_vol", "lot"]]


@dataclass(frozen=True)
class Signal:
    symbol: str
    side: str            # "CE" or "PE"
    expiry: date
    strike: float
    ref_price: float     # the option's close (or settle) on the signal day
    z: float
    iv_before: float
    iv_after: float
    lot: float | None
    liq_rank: int
    future: float


def find_signals(history: list[pd.DataFrame], *, iv_crush_pct: float = 15, min_abs_z: float = 1.0,
                 liquidity_top: int = 100, liquidity_lookback: int = 60, dedup_sessions: int = 40,
                 vol_sessions: int = 20, calls_only: bool = False) -> list[Signal]:
    """Signals for the LAST day in `history` (a list of `atm_rows` frames, oldest first, consecutive trading
    days). Earlier days give the volatility, the liquidity rank and the results already seen."""
    frames = [h for h in history if h is not None and not h.empty]
    if len(frames) < vol_sessions + 2:
        return []
    panel = pd.concat(frames, ignore_index=True)
    days = sorted(panel.date.unique())
    k_of = {d: i for i, d in enumerate(days)}
    panel["k"] = panel.date.map(k_of)
    last_k = len(days) - 1
    panel = panel.sort_values(["sym", "k"])
    g = panel.groupby("sym")
    panel["iv_prev"], panel["exp_prev"], panel["k_prev"] = g.iv.shift(1), g.exp.shift(1), g.k.shift(1)
    panel["F_prev"] = g.F.shift(1)
    crush = (panel.k_prev == panel.k - 1) & (panel.exp_prev == panel.exp) & \
            (panel.iv / panel.iv_prev <= 1 - iv_crush_pct / 100)
    panel["crush"] = crush.fillna(False)
    lr = np.log(panel.F / panel.F_prev).where(panel.k_prev == panel.k - 1)
    # daily volatility up to day A (the day before the crush day), from the returns ending at A
    panel["sd_prev"] = lr.groupby(panel.sym).transform(
        lambda s: s.rolling(vol_sessions, min_periods=vol_sessions).std().shift(1))
    # point-in-time liquidity: median ATM CE+PE volume over the lookback, ending the day before
    vol = panel.pivot_table(index="k", columns="sym", values="atm_vol")
    window = vol.iloc[max(0, last_k - liquidity_lookback):last_k]
    med = window.median().where(window.count() >= min(40, liquidity_lookback))
    rank = med.rank(ascending=False)

    out = []
    for sym, rows in panel[panel.crush].groupby("sym"):
        kept, last = [], -10**9
        for r in rows.itertuples():            # first results day in each window, as in the research
            if r.k - last >= dedup_sessions:
                kept.append(r)
                last = r.k
        r = kept[-1] if kept else None
        if r is None or r.k != last_k:
            continue
        rk = rank.get(sym)
        if rk is None or not (rk <= liquidity_top) or not (r.sd_prev > 0):
            continue
        z = math.log(r.F / r.F_prev) / r.sd_prev
        if abs(z) < min_abs_z or (calls_only and z < 0):
            continue
        side = "CE" if z > 0 else "PE"
        out.append(Signal(sym, side, pd.Timestamp(r.exp).date(), float(r.strike),
                          float(r.ce if side == "CE" else r.pe), round(z, 3), float(r.iv_prev), float(r.iv),
                          None if pd.isna(r.lot) else float(r.lot), int(rk), float(r.F)))
    return sorted(out, key=lambda s: -abs(s.z))
