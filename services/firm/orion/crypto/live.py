"""Crypto OpenAlgo market access for the crypto desk (read-only)."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta

import httpx
import pandas as pd

from orion.backtest.crypto_research import to_frame
from orion.crypto.desk import Market
from orion.data.openalgo_client import OpenAlgoError, OpenAlgoReadClient

log = logging.getLogger("orion.crypto")
EXCHANGE = "CRYPTO"
#: CoinDCX's public futures ticker (no account, no key): current funding rate `fr` and mark price `mp` per contract.
#: OpenAlgo does not expose funding, so the desk reads it here.
COINDCX_FUTURES = "https://public.coindcx.com/market_data/v3/current_prices/futures/rt"


def coindcx_pair(symbol: str) -> str:
    """OpenAlgo's BTCUSDFUT -> CoinDCX's B-BTC_USDT."""
    return f"B-{symbol.removesuffix('USDFUT').removesuffix('USDTFUT')}_USDT"


class FundingRates:
    """Funding rate and mark price per contract, fetched at most once a minute."""

    def __init__(self, url: str = COINDCX_FUTURES, transport: httpx.BaseTransport | None = None, ttl: float = 60):
        self.url, self.ttl = url, ttl
        self._http = httpx.Client(timeout=10, transport=transport)
        self._prices: dict = {}
        self._at = float("-inf")  # never fetched; 0.0 would look fresh just after the machine boots
        self._lock = threading.Lock()

    def __call__(self, symbol: str) -> tuple[float, float] | None:
        with self._lock:
            if time.monotonic() - self._at > self.ttl:
                r = self._http.get(self.url)
                r.raise_for_status()
                body = r.json()
                self._prices = body.get("prices", body) if isinstance(body, dict) else {}
                self._at = time.monotonic()
            row = self._prices.get(coindcx_pair(symbol)) or {}
        try:
            rate, mark = float(row["fr"]), float(row.get("mp") or row["ls"])
        except (KeyError, TypeError, ValueError):
            return None
        return (rate, mark) if mark > 0 else None


def live_market(client: OpenAlgoReadClient, funding: FundingRates | None = None) -> Market:
    lots: dict[str, float] = {}

    def bars(sym: str, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        # history takes calendar days; a day either side covers the broker's IST day boundaries
        rows = client.history(sym, EXCHANGE, interval, (start - timedelta(days=1)).date().isoformat(),
                              (end + timedelta(days=1)).date().isoformat()) or []
        return to_frame(rows)

    def quote(sym: str):
        try:
            q = client.quotes(sym, EXCHANGE)
            return q if isinstance(q, dict) else None
        except OpenAlgoError as e:
            log.warning("Crypto: no quote for %s (%s)", sym, e)
            return None

    def lot(sym: str) -> float:
        if sym not in lots:
            try:
                row = next((r for r in client.search(sym, EXCHANGE) or [] if r.get("symbol") == sym), None)
                lots[sym] = float(row.get("lotsize") or 0) if row else 0.0
            except (OpenAlgoError, TypeError, ValueError) as e:
                log.warning("Crypto: no lot size for %s (%s)", sym, e)
                return 0.0
        return lots[sym]

    return Market(bars, quote, lot, funding if funding is not None else FundingRates())
