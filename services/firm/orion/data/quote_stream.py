"""Live quotes from OpenAlgo's WebSocket proxy, for stop and target checks between REST polls.

A background thread owns an asyncio loop that keeps one connection to the proxy: it authenticates with the
OpenAlgo API key, subscribes to the symbols the runner watches, and stores the latest LTP per symbol with the
local time it arrived. Callers read `last()`, which returns None when a price is missing or older than
`max_age_s`; the caller then falls back to REST. Nothing here blocks the trading loop.

Charts share the same connection: `view()` adds a symbol for as long as a chart shows it (counted, so two
tabs on one symbol subscribe once), and `listen()` hands every tick to a callback on the stream thread.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time

log = logging.getLogger("orion.data.quote_stream")

#: How often the connection loop reconciles the watch list with the proxy's subscriptions.
RECONCILE_S = 1.0


class QuoteStream:
    def __init__(self, url: str, api_key: str, *, mode: str = "Quote") -> None:
        self.url = url
        self.api_key = api_key
        self.mode = mode
        self._lock = threading.Lock()
        self._watch: set[tuple[str, str]] = set()
        self._views: dict[tuple[str, str], int] = {}  # chart viewers per pair
        self._listeners: list = []
        self._subscribed: set[tuple[str, str]] = set()
        self._ticks: dict[tuple[str, str], tuple[float, float]] = {}  # (symbol, exchange) -> (ltp, monotonic)
        self._connected = False
        self._thread: threading.Thread | None = None
        self._ws = None

    # -- caller side -------------------------------------------------------

    def start(self) -> None:
        if self._thread is None and self.api_key and self.url:
            self._thread = threading.Thread(target=self._run, name="quote-stream", daemon=True)
            self._thread.start()

    @property
    def connected(self) -> bool:
        return self._connected

    def watch(self, pairs) -> None:
        """Replace the set of (symbol, exchange) pairs to stream. Cheap; the loop applies the change."""
        with self._lock:
            self._watch = {(s, e) for s, e in pairs}

    def view(self, symbol: str, exchange: str) -> None:
        """Stream a pair for a chart until the matching `unview()`, whatever the runner watches."""
        with self._lock:
            key = (symbol, exchange)
            self._views[key] = self._views.get(key, 0) + 1

    def unview(self, symbol: str, exchange: str) -> None:
        with self._lock:
            key = (symbol, exchange)
            n = self._views.get(key, 0) - 1
            if n > 0:
                self._views[key] = n
            else:
                self._views.pop(key, None)

    def listen(self, callback) -> None:
        """Call `callback(symbol, exchange, data)` for every tick, on the stream thread. Keep it quick."""
        with self._lock:
            self._listeners = [*self._listeners, callback]

    def unlisten(self, callback) -> None:
        with self._lock:
            self._listeners = [c for c in self._listeners if c is not callback]

    def last(self, symbol: str, exchange: str, max_age_s: float = 15.0) -> float | None:
        tick = self._ticks.get((symbol, exchange))
        if tick is None or not self._connected:
            return None
        ltp, at = tick
        if time.monotonic() - at > max_age_s:
            return None
        return ltp

    # -- stream side -------------------------------------------------------

    def _run(self) -> None:
        asyncio.run(self._main())

    async def _main(self) -> None:
        backoff = 1.0
        while True:
            try:
                await self._session()
                backoff = 1.0
            except Exception as e:  # noqa: BLE001 - reconnect on any failure
                log.warning("quote stream dropped: %s", e)
            self._connected = False
            self._subscribed.clear()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)

    async def _session(self) -> None:
        import websockets

        async with websockets.connect(self.url, open_timeout=10, ping_interval=20) as ws:
            self._ws = ws
            await ws.send(json.dumps({"action": "authenticate", "api_key": self.api_key}))
            reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
            if reply.get("type") != "auth" or reply.get("status") != "success":
                raise RuntimeError(f"authentication failed: {reply.get('message', reply)}")
            self._connected = True
            log.info("quote stream connected to %s", self.url)
            reader = asyncio.create_task(self._read(ws))
            try:
                while not reader.done():
                    await self._reconcile(ws)
                    await asyncio.sleep(RECONCILE_S)
                reader.result()  # re-raise a read failure so the caller reconnects
            finally:
                reader.cancel()

    async def _reconcile(self, ws) -> None:
        with self._lock:
            want = set(self._watch) | set(self._views)
        add = want - self._subscribed
        drop = self._subscribed - want
        if add:
            await ws.send(json.dumps({"action": "subscribe", "mode": self.mode,
                                      "symbols": [{"symbol": s, "exchange": e} for s, e in sorted(add)]}))
            self._subscribed |= add
        if drop:
            await ws.send(json.dumps({"action": "unsubscribe",
                                      "symbols": [{"symbol": s, "exchange": e} for s, e in sorted(drop)]}))
            self._subscribed -= drop
            for key in drop:
                self._ticks.pop(key, None)

    async def _read(self, ws) -> None:
        async for raw in ws:
            self.handle(raw)

    def handle(self, raw: str | bytes) -> None:
        """Store one message from the proxy. Public so tests can feed messages without a socket."""
        try:
            msg = json.loads(raw)
        except (TypeError, ValueError):
            return
        if msg.get("type") == "subscribe" and msg.get("status") != "success":
            log.warning("quote stream subscribe %s: %s", msg.get("status"), msg.get("subscriptions", msg))
            return
        if msg.get("type") != "market_data":
            return
        data = msg.get("data") or {}
        ltp = data.get("ltp")
        try:
            price = float(ltp)
        except (TypeError, ValueError):
            return
        if price > 0 and msg.get("symbol") and msg.get("exchange"):
            self._ticks[(msg["symbol"], msg["exchange"])] = (price, time.monotonic())
            for callback in self._listeners:
                try:
                    callback(msg["symbol"], msg["exchange"], data)
                except Exception:
                    log.exception("quote listener failed")
