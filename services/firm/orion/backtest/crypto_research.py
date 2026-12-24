"""Crypto strategy research: which price action holds up on BTC / ETH / SOL perpetuals, after fees.

    uv run python -m orion.backtest.crypto_research fetch                 # cache candles from the crypto OpenAlgo
    uv run python -m orion.backtest.crypto_research run                   # every variant, holdout excluded
    uv run python -m orion.backtest.crypto_research run --holdout NAME…   # the final pick(s) on the last 6 months

Bar-based, 24/7, no sessions or recorder. Every result is in R (1R = the distance from the fill to the initial
stop), after a round-trip fee, slippage and funding. Entries fill at the next bar's open; when a bar touches both
stop and target the stop is assumed first. One position per coin per variant at a time.

Orion's own setups (orion.quant.setups.detect) are run unchanged. They group bars by calendar date, and ORB and
VWAP read a market-open time, so each crypto "session" is made by shifting timestamps until its anchor (UTC
midnight, the London or the New York open) falls at 00:00; the shift only changes what counts as "today".

Results are judged on stability, not one number: by calendar quarter, by coin, and against parameter neighbours.
The last HOLDOUT_DAYS are never touched by `run` and are only read for the picks named with --holdout.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from orion.config.schema import (
    EmaPullbackConfig,
    FvgConfig,
    LiquiditySweepConfig,
    OrbConfig,
    SupplyDemandConfig,
    VwapReversionConfig,
)
from orion.quant.indicators import adx, atr, ema
from orion.quant.setups import detect

log = logging.getLogger("orion.crypto_research")

EXCHANGE = "CRYPTO"
COINS = ("BTC", "ETH", "SOL")
TIMEFRAMES = ("5m", "15m", "1h", "4h")
TF_MINUTES = {"5m": 5, "15m": 15, "1h": 60, "4h": 240}
HISTORY_DAYS = {"5m": 400, "15m": 1100, "1h": 1100, "4h": 1100}   # 5m: about a year (the detector is per-bar)
CHUNK_DAYS = {"5m": 60, "15m": 180, "1h": 600, "4h": 1100}         # per history call
HOLDOUT_DAYS = 182
WINDOW = 320          # bars handed to a detector each step (setups look back at most ~150 bars plus warmup)
MAX_HOLD_BARS = 400   # a position still open after this many bars is closed at the bar's close
CACHE = Path(__file__).resolve().parents[4] / ".orion" / "crypto"

#: Session anchors, as the UTC hour that becomes "00:00".
ANCHORS = {"utc": 0, "london": 8, "ny": 13}   # 13:00 UTC ≈ 18:30 IST (NY pre-open, 30 min before the cash open)


@dataclass(frozen=True)
class Costs:
    round_trip_pct: float = 0.10   # taker 0.05% each way
    slippage_pct: float = 0.02     # each way
    funding_pct_8h: float = 0.01   # charged on every 8 hours held, whichever side (conservative)

    def frac(self, hold_hours: float) -> float:
        return (self.round_trip_pct + 2 * self.slippage_pct + self.funding_pct_8h * hold_hours / 8) / 100


# ------------------------------------------------------------------ data ---


def symbol_for(coin: str) -> str:
    return f"{coin}USDFUT"


def cache_path(coin: str, tf: str) -> Path:
    return CACHE / f"{coin}_{tf}.parquet"


def fetch(coins: Iterable[str] = COINS, tfs: Iterable[str] = TIMEFRAMES, client=None) -> None:
    """Download perpetual candles from the crypto OpenAlgo into the parquet cache (newest HISTORY_DAYS)."""
    from orion.data.openalgo_client import crypto_client

    own = client is None
    client = client or crypto_client()
    CACHE.mkdir(parents=True, exist_ok=True)
    try:
        for coin in coins:
            for tf in tfs:
                end = datetime.now(UTC).date()
                start = end - timedelta(days=HISTORY_DAYS[tf])
                rows: list[dict] = []
                a = start
                while a <= end:
                    b = min(end, a + timedelta(days=CHUNK_DAYS[tf]))
                    try:
                        rows += client.history(symbol_for(coin), EXCHANGE, tf, a.isoformat(), b.isoformat()) or []
                    except Exception as e:  # noqa: BLE001 - a missing early chunk only shortens the history
                        log.warning("%s %s %s..%s: %s", coin, tf, a, b, e)
                    a = b + timedelta(days=1)
                df = to_frame(rows)
                df.to_parquet(cache_path(coin, tf))
                span = f"{df.index[0]:%Y-%m-%d} → {df.index[-1]:%Y-%m-%d}" if len(df) else "empty"
                print(f"{coin} {tf}: {len(df):,} bars, {span}")
    finally:
        if own:
            client.close()


def to_frame(rows: list[dict]) -> pd.DataFrame:
    """OpenAlgo history rows → OHLCV indexed by UTC time, sorted, de-duplicated."""
    good = [r for r in rows if isinstance(r, dict) and r.get("timestamp") is not None]
    if not good:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"],
                            index=pd.DatetimeIndex([], tz=UTC, name="ts"))
    df = pd.DataFrame(good)
    ts = df["timestamp"]
    idx = (pd.to_datetime(ts.astype("int64"), unit="s", utc=True) if pd.api.types.is_numeric_dtype(ts)
           else pd.to_datetime(ts, utc=True))
    out = df[["open", "high", "low", "close"]].astype(float)
    out["volume"] = pd.to_numeric(df.get("volume", 0), errors="coerce").fillna(0.0)
    out.index = pd.DatetimeIndex(idx, name="ts")
    return out[~out.index.duplicated(keep="last")].sort_index()


def load(coin: str, tf: str) -> pd.DataFrame:
    return pd.read_parquet(cache_path(coin, tf))


# -------------------------------------------------------------- variants ---


@dataclass(frozen=True)
class Variant:
    name: str
    family: str                 # "setup" | "ema_cross" | "donchian"
    timeframe: str
    params: tuple = ()          # ((key, value), ...)
    exit: str = "fixed"         # fixed | trail | opposite
    filter: str = "none"        # none | htf | adx

    def p(self) -> dict[str, Any]:
        return dict(self.params)


SETUP_CFG = {
    "ema_pullback": EmaPullbackConfig, "orb": OrbConfig, "liquidity_sweep": LiquiditySweepConfig,
    "sd_zone": SupplyDemandConfig, "fvg": FvgConfig, "vwap_reversion": VwapReversionConfig,
}
SESSION_SETUPS = ("orb", "vwap_reversion")


def variants() -> list[Variant]:
    out: list[Variant] = []
    for tf in TIMEFRAMES:
        for setup in SETUP_CFG:
            anchors = ANCHORS if setup in SESSION_SETUPS else {"utc": 0}
            if setup == "orb" and tf in ("1h", "4h"):
                continue   # an opening range of one hourly bar is not an opening range
            for anchor in anchors:
                for ex in ("fixed", "trail"):
                    for flt in ("none", "htf"):
                        out.append(Variant(f"{setup}@{anchor} {tf} {ex} {flt}", "setup", tf,
                                           (("setup", setup), ("anchor", anchor)), ex, flt))
        if tf in ("15m", "1h", "4h"):
            for fast, slow in ((10, 30), (20, 50), (30, 100), (50, 200)):
                for ex in ("opposite", "trail"):
                    out.append(Variant(f"ema{fast}/{slow} {tf} {ex}", "ema_cross", tf,
                                       (("fast", fast), ("slow", slow), ("stop_atr", 2.0)), ex))
            for n in (20, 55, 100):
                for ex in ("opposite", "trail"):
                    out.append(Variant(f"donchian{n} {tf} {ex}", "donchian", tf, (("n", n), ("stop_atr", 2.0)), ex))
    return out


# ------------------------------------------------------------ signals -------


@dataclass
class Signal:
    i: int            # signal bar index; the fill is at bar i+1's open
    side: str
    stop: float
    target: float | None


def _shifted(bars: pd.DataFrame, anchor: str) -> pd.DataFrame:
    """Same bars, timestamps moved so the anchor hour falls at 00:00 (what the setups call the session open)."""
    out = bars.copy()
    out.index = (bars.index - pd.Timedelta(hours=ANCHORS[anchor])).tz_convert(UTC)
    return out


def htf_trend(bars: pd.DataFrame, tf: str) -> np.ndarray:
    """+1 / -1 / 0 per bar: EMA20 vs EMA50 on the timeframe four times higher, known at the bar's close."""
    rule = f"{TF_MINUTES[tf] * 4}min"
    h = bars["close"].resample(rule, label="right", closed="left").last().dropna().to_frame("close")
    up = np.sign(ema(h, 20) - ema(h, 50))
    # The HTF bar labelled T closes at T: use only HTF bars closed at or before each bar's close time.
    closes = bars.index + pd.Timedelta(minutes=TF_MINUTES[tf])
    return up.reindex(closes, method="ffill").fillna(0).to_numpy()


def setup_config(setup: str, tf: str):
    cfg = SETUP_CFG[setup]()
    if setup == "orb":
        cfg = cfg.model_copy(update={"range_minutes": max(15, TF_MINUTES[tf] * 2), "valid_until": "02:15"})
    return cfg


def detect_all(bars: pd.DataFrame, setup: str, anchor: str, tf: str) -> pd.DataFrame:
    """The setup's candidate at every bar's close (side, stop, target; NaN side when none), indexed like `bars`."""
    cfg = setup_config(setup, tf)
    sb = _shifted(bars, anchor)
    side = np.full(len(bars), "", dtype=object)
    stop = np.full(len(bars), np.nan)
    target = np.full(len(bars), np.nan)
    for i in range(200, len(bars)):
        c = detect(setup, sb.iloc[i + 1 - WINDOW if i + 1 > WINDOW else 0: i + 1], "X", EXCHANGE, cfg, "00:00")
        if c is not None:
            side[i], stop[i], target[i] = c.side, c.stop, c.target
    return pd.DataFrame({"side": side, "stop": stop, "target": target}, index=bars.index)


def signal_cache(coin: str, tf: str, setup: str, anchor: str) -> Path:
    return CACHE / "signals" / f"{setup}@{anchor}_{coin}_{tf}.parquet"


def cached_signals(bars: pd.DataFrame, coin: str, tf: str, setup: str, anchor: str) -> pd.DataFrame:
    path = signal_cache(coin, tf, setup, anchor)
    if path.exists() and path.stat().st_mtime >= cache_path(coin, tf).stat().st_mtime:
        table = pd.read_parquet(path)
        if len(table) == len(bars):
            return table
    table = detect_all(bars, setup, anchor, tf)
    path.parent.mkdir(parents=True, exist_ok=True)
    table.to_parquet(path)
    return table


def _precompute(args: tuple[str, str, str, str]) -> str:
    coin, tf, setup, anchor = args
    if cache_path(coin, tf).exists():
        cached_signals(load(coin, tf), coin, tf, setup, anchor)
    return f"{setup}@{anchor} {coin} {tf}"


def setup_signals(bars: pd.DataFrame, v: Variant, coin: str = "") -> Callable[[int], Signal | None]:
    p = v.p()
    table = (cached_signals(bars, coin, v.timeframe, p["setup"], p["anchor"]) if coin
             else detect_all(bars, p["setup"], p["anchor"], v.timeframe))
    side, stop, target = table["side"].to_numpy(), table["stop"].to_numpy(), table["target"].to_numpy()
    trend = htf_trend(bars, v.timeframe) if v.filter == "htf" else None
    adx_v = adx(bars, 14)["adx"].to_numpy() if v.filter == "adx" else None

    def at(i: int) -> Signal | None:
        if not side[i]:
            return None
        if trend is not None and trend[i] != (1 if side[i] == "BUY" else -1):
            return None
        if adx_v is not None and not adx_v[i] >= 20:
            return None
        return Signal(i, side[i], float(stop[i]), float(target[i]))
    return at


def trend_signals(bars: pd.DataFrame, v: Variant) -> tuple[Callable[[int], Signal | None], Callable[[int, str], bool]]:
    """Entry on a cross / breakout; `exit_now(i, side)` is the opposite condition at bar i's close."""
    p = v.p()
    a = atr(bars, 14).to_numpy()
    close = bars["close"].to_numpy()
    if v.family == "ema_cross":
        f, s = ema(bars, p["fast"]).to_numpy(), ema(bars, p["slow"]).to_numpy()
        up = f > s

        def entry(i: int) -> Signal | None:
            if i < p["slow"] * 3 or up[i] == up[i - 1] or not a[i] > 0:
                return None
            side = "BUY" if up[i] else "SELL"
            stop = close[i] - p["stop_atr"] * a[i] if side == "BUY" else close[i] + p["stop_atr"] * a[i]
            return Signal(i, side, stop, None)

        def exit_now(i: int, side: str) -> bool:
            return (not up[i]) if side == "BUY" else bool(up[i])
        return entry, exit_now

    n = p["n"]
    hi = bars["high"].rolling(n).max().shift(1).to_numpy()
    lo = bars["low"].rolling(n).min().shift(1).to_numpy()
    hx = bars["high"].rolling(max(2, n // 2)).max().shift(1).to_numpy()
    lx = bars["low"].rolling(max(2, n // 2)).min().shift(1).to_numpy()

    def entry(i: int) -> Signal | None:
        if i < n + 20 or not a[i] > 0:
            return None
        if close[i] > hi[i]:
            return Signal(i, "BUY", close[i] - p["stop_atr"] * a[i], None)
        if close[i] < lo[i]:
            return Signal(i, "SELL", close[i] + p["stop_atr"] * a[i], None)
        return None

    def exit_now(i: int, side: str) -> bool:
        return close[i] < lx[i] if side == "BUY" else close[i] > hx[i]
    return entry, exit_now


# ------------------------------------------------------------ simulator -----


@dataclass
class Trade:
    coin: str
    entry_ts: str
    exit_ts: str
    side: str
    gross_r: float
    cost_r: float
    net_r: float
    bars: int
    reason: str


def simulate(bars: pd.DataFrame, v: Variant, coin: str, costs: Costs, start: datetime | None = None,
             end: datetime | None = None, *, use_cache: bool = False) -> list[Trade]:
    """Walk the bars once. Signals are read at a bar's close; the fill is the next bar's open."""
    o, h, l, c = (bars[k].to_numpy() for k in ("open", "high", "low", "close"))
    idx = bars.index
    n = len(bars)
    if v.family == "setup":
        entry, exit_now = setup_signals(bars, v, coin if use_cache else ""), None
    else:
        entry, exit_now = trend_signals(bars, v)
    lo_i = int(idx.searchsorted(start)) if start else 0
    hi_i = int(idx.searchsorted(end)) if end else n
    trades: list[Trade] = []
    tf_h = TF_MINUTES[v.timeframe] / 60
    i = max(lo_i, 1)
    while i < hi_i - 1:
        sig = entry(i)
        if sig is None:
            i += 1
            continue
        k = i + 1
        fill = o[k]
        long = sig.side == "BUY"
        risk = (fill - sig.stop) if long else (sig.stop - fill)
        if not risk > 0 or risk / fill < 0.0005:   # gapped through the stop, or a stop inside the spread
            i += 1
            continue
        stop, target = sig.stop, sig.target if v.exit == "fixed" else None
        best = fill
        reason, px, j = "max_hold", None, k
        for j in range(k, min(n, k + MAX_HOLD_BARS)):
            hit_stop = l[j] <= stop if long else h[j] >= stop
            if hit_stop:
                px, reason = (min(stop, o[j]) if long else max(stop, o[j])), "stop"
                break
            if target is not None and (h[j] >= target if long else l[j] <= target):
                px, reason = (max(target, o[j]) if long else min(target, o[j])), "target"
                break
            # update at the close: trail (breakeven at 1R, then 1.5R behind the best close) or opposite signal
            best = max(best, c[j]) if long else min(best, c[j])
            if v.exit == "trail":
                moved = (best - fill) / risk if long else (fill - best) / risk
                if moved >= 1.0:
                    trail = best - 1.5 * risk if long else best + 1.5 * risk
                    be = fill
                    stop = max(stop, be, trail) if long else min(stop, be, trail)
            if exit_now is not None and exit_now(j, sig.side) and v.exit in ("opposite", "trail"):
                px, reason = c[j], "opposite"
                break
        else:
            px = c[j]
        if px is None:
            px = c[j]
        gross = ((px - fill) if long else (fill - px)) / risk
        cost = costs.frac((j - k + 1) * tf_h) * fill / risk
        trades.append(Trade(coin, idx[k].isoformat(), idx[j].isoformat(), sig.side, round(gross, 4),
                            round(cost, 4), round(gross - cost, 4), j - k + 1, reason))
        i = j + 1
    return trades


# -------------------------------------------------------------- summary -----


@dataclass
class Summary:
    variant: str
    family: str
    timeframe: str
    trades: int
    per_month: float
    win_pct: float
    gross_r: float
    cost_r: float
    net_r: float
    pf: float
    max_dd_r: float
    quarters: int
    quarters_pos_pct: float
    coins_pos: int
    by_coin: dict[str, float] = field(default_factory=dict)


def summarize(v: Variant, trades: list[Trade], months: float) -> Summary:
    if not trades:
        return Summary(v.name, v.family, v.timeframe, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, {})
    df = pd.DataFrame([asdict(t) for t in trades])
    df["exit"] = pd.to_datetime(df["exit_ts"], utc=True)
    df = df.sort_values("exit")
    eq = df["net_r"].cumsum()
    dd = float((eq - eq.cummax()).min())
    wins, losses = df.loc[df.net_r > 0, "net_r"].sum(), -df.loc[df.net_r < 0, "net_r"].sum()
    q = df.groupby(df["exit"].dt.tz_convert(None).dt.to_period("Q"))["net_r"].sum()
    by_coin = df.groupby("coin")["net_r"].mean().round(3).to_dict()
    return Summary(v.name, v.family, v.timeframe, len(df), round(len(df) / max(months, 1e-9), 1),
                   round(100 * (df.net_r > 0).mean(), 1), round(df.gross_r.mean(), 3), round(df.cost_r.mean(), 3),
                   round(df.net_r.mean(), 3), round(wins / losses, 2) if losses else math.inf, round(dd, 1),
                   len(q), round(100 * (q > 0).mean(), 0), sum(1 for x in by_coin.values() if x > 0), by_coin)


def passes(s: Summary) -> bool:
    return s.trades >= 60 and s.net_r > 0 and s.quarters_pos_pct >= 60 and s.coins_pos >= 2


def _run_one(args: tuple[Variant, Costs, bool]) -> tuple[Summary, list[Trade]]:
    v, costs, holdout = args
    trades: list[Trade] = []
    months = 0.0
    for coin in COINS:
        path = cache_path(coin, v.timeframe)
        if not path.exists():
            continue
        bars = load(coin, v.timeframe)
        if bars.empty:
            continue
        cut = bars.index[-1] - pd.Timedelta(days=HOLDOUT_DAYS)
        start, end = (cut, None) if holdout else (None, cut)
        trades += simulate(bars, v, coin, costs, start, end, use_cache=True)
        span = (bars.index[-1] - cut) if holdout else (cut - bars.index[0])
        months = max(months, span.days / 30.44)
    return summarize(v, trades, months), trades


def run(selected: list[Variant], costs: Costs, holdout: bool = False, workers: int = 8) -> list[Summary]:
    jobs = sorted({(coin, v.timeframe, v.p()["setup"], v.p()["anchor"]) for v in selected if v.family == "setup"
                   for coin in COINS})
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for done in pool.map(_precompute, jobs):   # detector pass, once per setup × anchor × coin × timeframe
            log.info("signals ready: %s", done)
        results = list(pool.map(_run_one, [(v, costs, holdout) for v in selected]))
    tag = "holdout" if holdout else "research"
    CACHE.mkdir(parents=True, exist_ok=True)
    rows = [asdict(s) for s, _ in results]
    (CACHE / f"results_{tag}_{costs.round_trip_pct:g}.json").write_text(json.dumps(rows, indent=1, default=str))
    return [s for s, _ in results]


def table(rows: list[Summary], top: int = 40) -> str:
    rows = sorted(rows, key=lambda s: s.net_r, reverse=True)[:top]
    head = (f"{'variant':38} {'n':>5} {'/mo':>5} {'win%':>5} {'gross':>6} {'cost':>5} {'net R':>6} {'PF':>5} "
            f"{'DD R':>6} {'Q+%':>4} {'coins':>5}  by coin")
    lines = [head, "-" * len(head)]
    for s in rows:
        flag = " ✓" if passes(s) else ""
        coins = " ".join(f"{k}{v:+.2f}" for k, v in sorted(s.by_coin.items()))
        lines.append(f"{s.variant:38} {s.trades:5d} {s.per_month:5.1f} {s.win_pct:5.1f} {s.gross_r:6.3f} "
                     f"{s.cost_r:5.2f} {s.net_r:6.3f} {s.pf:5.2f} {s.max_dd_r:6.1f} {s.quarters_pos_pct:4.0f} "
                     f"{s.coins_pos:5d}  {coins}{flag}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="crypto_research")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--coins", nargs="*", default=list(COINS))
    f.add_argument("--tf", nargs="*", default=list(TIMEFRAMES))
    r = sub.add_parser("run")
    r.add_argument("--fee", type=float, default=0.10, help="round-trip fee %% (slippage and funding on top)")
    r.add_argument("--only", default="", help="substring filter on variant names")
    r.add_argument("--holdout", nargs="*", default=None, help="exact variant names to judge on the holdout")
    r.add_argument("--workers", type=int, default=8)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    if a.cmd == "fetch":
        fetch(a.coins, a.tf)
        return
    costs = Costs(round_trip_pct=a.fee)
    allv = variants()
    if a.holdout is not None:
        chosen = [v for v in allv if v.name in set(a.holdout)]
        print(table(run(chosen, costs, holdout=True, workers=a.workers), top=len(chosen)))
        return
    chosen = [v for v in allv if a.only in v.name]
    print(f"{len(chosen)} variants, fee {a.fee}% round trip + slippage + funding; holdout (last {HOLDOUT_DAYS} days)"
          " excluded")
    print(table(run(chosen, costs, workers=a.workers)))


if __name__ == "__main__":
    main()

