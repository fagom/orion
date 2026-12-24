"""The crypto desk's two 4-hour trend rules, exactly as orion.backtest.crypto_research tested them.

    donchian55  enter when a bar closes above the highest high (below the lowest low) of the previous N bars;
                exit when a bar closes below the lowest low (above the highest high) of the previous N/2 bars
    ema20_50    enter when the fast EMA crosses the slow EMA at a bar's close; exit on the opposite cross

Both place the initial stop `stop_atr` ATRs (14 bars) from the signal bar's close. Signals are read at a bar's
close; the desk fills right after it (the research filled at the next bar's open).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import pandas as pd

from orion.config.schema import CryptoConfig
from orion.quant.indicators import atr, ema


@dataclass
class RuleState:
    strategy: str
    bar_ts: str
    close: float
    atr: float
    entry: str | None        # "BUY" / "SELL" when this bar is an entry signal
    exit_long: bool          # this bar's close ends a long
    exit_short: bool         # this bar's close ends a short
    stop: float | None       # initial stop for an entry on this bar
    detail: dict[str, float]

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return {k: (round(v, 8) if isinstance(v, float) else v) for k, v in d.items()}

    def exits(self, side: str) -> bool:
        return self.exit_long if side == "BUY" else self.exit_short


def warmup(cfg: CryptoConfig) -> int:
    """Closed bars a rule needs before it may signal (the research's warm-up)."""
    return max(cfg.donchian_bars + 20, cfg.ema_slow * 3, 60)


def state(strategy: str, bars: pd.DataFrame, cfg: CryptoConfig) -> RuleState | None:
    """The rule's reading of the last (closed) bar, or None without enough history."""
    if len(bars) < warmup(cfg) + 1:
        return None
    close = bars["close"]
    a = float(atr(bars, 14).iloc[-1])
    c = float(close.iloc[-1])
    ts = bars.index[-1].isoformat()
    if strategy == "donchian55":
        n = cfg.donchian_bars
        hi = float(bars["high"].iloc[-n - 1:-1].max())
        lo = float(bars["low"].iloc[-n - 1:-1].min())
        m = max(2, n // 2)
        hx = float(bars["high"].iloc[-m - 1:-1].max())
        lx = float(bars["low"].iloc[-m - 1:-1].min())
        entry = "BUY" if c > hi else "SELL" if c < lo else None
        detail = {"channel_high": hi, "channel_low": lo, "exit_high": hx, "exit_low": lx}
        exit_long, exit_short = c < lx, c > hx
    elif strategy == "ema20_50":
        f, s = ema(bars, cfg.ema_fast), ema(bars, cfg.ema_slow)
        up, was_up = bool(f.iloc[-1] > s.iloc[-1]), bool(f.iloc[-2] > s.iloc[-2])
        entry = None if up == was_up else ("BUY" if up else "SELL")
        detail = {"ema_fast": float(f.iloc[-1]), "ema_slow": float(s.iloc[-1])}
        exit_long, exit_short = not up, up
    else:
        raise KeyError(f"Unknown crypto strategy '{strategy}'")
    stop = None
    if entry and a > 0:
        stop = c - cfg.stop_atr * a if entry == "BUY" else c + cfg.stop_atr * a
    elif entry:
        entry = None
    return RuleState(strategy, ts, c, a, entry, exit_long, exit_short, stop, detail)


REASONS = {
    ("donchian55", "enter"): "closed beyond the {n}-bar channel",
    ("donchian55", "exit"): "closed back through the {m}-bar exit channel",
    ("ema20_50", "enter"): "EMA {f} crossed EMA {s}",
    ("ema20_50", "exit"): "EMA {f} crossed back through EMA {s}",
}


def reason(strategy: str, action: str, cfg: CryptoConfig) -> str:
    return REASONS[(strategy, action)].format(n=cfg.donchian_bars, m=max(2, cfg.donchian_bars // 2),
                                              f=cfg.ema_fast, s=cfg.ema_slow)
