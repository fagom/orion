"""Market data for the engine: live (OpenAlgo, read-only) or replay (pre-loaded bars).

Both expose the same three questions the engine asks: what completed bars
exist up to `now`, what price would a market order fill at now, and where
is each open symbol trading (as high/low/last since the previous check).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Protocol

import pandas as pd

from orion.data.candles import CandleStore, completed, empty_bars, interval_delta, parse_history
from orion.data.openalgo_client import UNAVAILABLE, OpenAlgoReadClient

log = logging.getLogger("orion.market")


class MarketData(Protocol):
    def bars(self, symbol: str, exchange: str, interval: str, now: datetime, days: int) -> pd.DataFrame: ...

    def fill_price(self, symbol: str, exchange: str, now: datetime, side: str = "BUY") -> float | None: ...

    def marks(self, held: list[tuple[str, str, datetime]], now: datetime) -> dict[str, tuple[float, float, float]]:
        """For each held (symbol, exchange, opened_at): (high, low, last) since the previous check,
        never earlier than the position's entry. Symbols without a price right now are left out."""
        ...


class OpenAlgoMarket:
    def __init__(self, client: OpenAlgoReadClient, candles: CandleStore | None = None, stream=None):
        self.stream = stream
        self.client = client
        self.candles = candles

    def bars(self, symbol, exchange, interval, now, days) -> pd.DataFrame:
        start = (now - timedelta(days=days + 4)).strftime("%Y-%m-%d")  # weekends/holidays padding
        # End date is exclusive for some intervals on some brokers (Dhan 1h); ask through tomorrow and
        # let `completed` drop anything still forming.
        end = (now + timedelta(days=1)).strftime("%Y-%m-%d")
        rows = self.client.history(symbol, exchange, interval, start, end)
        bars = completed(parse_history(rows), interval, now)
        if self.candles is not None and not bars.empty:
            self.candles.upsert(symbol, exchange, interval, bars.tail(500))
        return bars

    #: Fills come from a live bid/ask, so the spread is already paid.
    fills_at_quote = True

    def fill_price(self, symbol, exchange, now, side="BUY") -> float | None:
        q = self.client.quotes(symbol, exchange)
        if not isinstance(q, dict):
            return None
        quote = q.get("ask") if side == "BUY" else q.get("bid")
        px = quote if quote and float(quote) > 0 else q.get("ltp")
        return float(px) if px else None

    def marks(self, held, now) -> dict[str, tuple[float, float, float]]:
        if not held:
            return {}
        out: dict[str, tuple[float, float, float]] = {}
        # Live stream first; REST only for symbols without a fresh tick.
        rest = []
        for s, e, _ in held:
            px = self.stream.last(s, e) if self.stream is not None else None
            if px:
                out[s] = (px, px, px)
            else:
                rest.append((s, e))
        if not rest:
            return out
        try:
            data = self.client.multiquotes(rest)
        except UNAVAILABLE as e:
            # Stops, square-off and the loss-limit halt all start here: keep the prices we do have.
            log.warning("No quotes for %s (%s)", ", ".join(s for s, _ in rest), str(e) or type(e).__name__)
            return out
        # OpenAlgo multiquotes returns a list of {symbol, exchange, data: {ltp, ...}}.
        for item in data if isinstance(data, list) else data.get("results", []):
            sym = item.get("symbol")
            ltp = (item.get("data") or {}).get("ltp")
            if sym and ltp:
                out[sym] = (float(ltp), float(ltp), float(ltp))
        return out


class ReplayMarket:
    """Steps through pre-loaded bars. `bars[(symbol, interval)]` must include warm-up history."""

    def __init__(self, bars: dict[tuple[str, str], pd.DataFrame], fill_interval: str, loader=None):
        self._bars = bars
        self.fill_interval = fill_interval
        # loader(symbol, interval) -> DataFrame for contracts not preloaded (option strikes picked at signal time)
        self._loader = loader
        self._last_mark: dict[str, datetime] = {}

    def bars(self, symbol, exchange, interval, now, days) -> pd.DataFrame:
        df = self._get(symbol, interval)
        return completed(df, interval, now) if df is not None else empty_bars()

    fills_at_quote = False

    def fill_price(self, symbol, exchange, now, side="BUY") -> float | None:
        """A market order placed at `now` fills at the open of the bar starting at `now`."""
        df = self._get(symbol, self.fill_interval)
        if df is None:
            return None
        upcoming = df[df.index >= now]
        return float(upcoming["open"].iloc[0]) if not upcoming.empty else None

    def marks(self, held, now) -> dict[str, tuple[float, float, float]]:
        out = {}
        for sym, _, opened_at in held:
            df = self._get(sym, self.fill_interval)
            if df is None:
                continue
            # Bars since the last check, but never from before this position was opened.
            prev = self._last_mark.get(sym)
            since = max(opened_at, prev) if prev is not None else opened_at
            done = completed(df, self.fill_interval, now)
            window = done[done.index >= since]
            if not window.empty:
                out[sym] = (float(window["high"].max()), float(window["low"].min()), float(window["close"].iloc[-1]))
            self._last_mark[sym] = now
        return out

    def _get(self, symbol: str, interval: str) -> pd.DataFrame | None:
        key = (symbol, interval)
        if key not in self._bars and self._loader is not None:
            self._bars[key] = self._loader(symbol, interval)
        return self._bars.get(key)

    def interval(self) -> timedelta:
        return interval_delta(self.fill_interval)
