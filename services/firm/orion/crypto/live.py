"""Crypto OpenAlgo market access for the crypto desk (read-only)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pandas as pd

from orion.backtest.crypto_research import to_frame
from orion.crypto.desk import Market
from orion.data.openalgo_client import OpenAlgoError, OpenAlgoReadClient

log = logging.getLogger("orion.crypto")
EXCHANGE = "CRYPTO"


def live_market(client: OpenAlgoReadClient) -> Market:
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

    return Market(bars, quote, lot)
