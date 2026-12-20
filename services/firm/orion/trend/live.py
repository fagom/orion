"""OpenAlgo-backed market access for the index trend desk (read-only)."""

from __future__ import annotations

import logging
from datetime import date, datetime

from orion.data.candles import IST
from orion.data.openalgo_client import OpenAlgoError, OpenAlgoReadClient
from orion.firm.option_chain import LiveChainSource
from orion.trend.desk import Market

log = logging.getLogger("orion.trend")


def bar_day(ts) -> date:
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(int(ts), IST).date()
    return date.fromisoformat(str(ts)[:10])


def live_market(client: OpenAlgoReadClient) -> Market:
    chains = LiveChainSource(client)

    def closes(sym: str, start: date, end: date) -> list[tuple[date, float]]:
        rows = client.history(sym, "NSE_INDEX", "D", start.isoformat(), end.isoformat()) or []
        return sorted((bar_day(r["timestamp"]), float(r["close"])) for r in rows
                      if isinstance(r, dict) and r.get("close") and r.get("timestamp") is not None)

    def quote(sym: str):
        try:
            q = client.quotes(sym, "NFO")
            return q if isinstance(q, dict) else None
        except OpenAlgoError as e:
            log.warning("Index trend: no quote for %s (%s)", sym, e)
            return None

    return Market(closes, chains.expiries, chains.chain, quote)
