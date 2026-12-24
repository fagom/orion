"""Charts: candles, live quotes and Orion's own trades for the chart page.

GET /api/chart/instruments  what the firm follows: desk watchlists (MCX names resolved to the front-month future),
                            the index trend desk, the long-term universe and every open position
GET /api/chart/bars         OHLCV pages from OpenAlgo history, newest first page then older ones (`before`);
                            3m/30m/4h/W/M are built from finer broker intervals; expired contracts fall back to
                            the recorder's candles
GET /api/chart/quote        last price (the runner's live stream when it has a fresh tick, else OpenAlgo quotes)
WS  /api/chart/stream       live ticks for one symbol, pushed from the runner's OpenAlgo WebSocket connection
GET /api/chart/trades       paper trades on the symbol, or option trades written on it, for markers and levels
Read-only, like everything that talks to OpenAlgo.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)

from orion.config.snapshot import load_snapshot
from orion.data.candles import IST, CandleStore, empty_bars, parse_history, resample
from orion.data.openalgo_client import (
    OpenAlgoError,
    OpenAlgoReadClient,
    crypto_client,
    crypto_configured,
)
from orion.data.recorder import exchanges_for
from orion.firm.instruments import LiveExpiries, resolve

from .auth import _user_from_cookies
from .firm_routes import _rows

log = logging.getLogger("orion.api.charts")

#: Shortest gap between two pushes on one chart socket: ticks in between are folded into the next push.
STREAM_MIN_GAP_S = 0.25

#: Chart interval -> (broker interval it is built from, calendar days per page).
INTERVALS: dict[str, tuple[str, int]] = {
    "1m": ("1m", 4),
    "3m": ("1m", 8),
    "5m": ("5m", 20),
    "15m": ("15m", 60),
    "30m": ("15m", 90),
    "1h": ("1h", 180),
    "4h": ("1h", 400),
    "D": ("D", 1100),
    "W": ("D", 3650),
    "M": ("D", 7300),
}
#: Minutes per intraday bar, for resampling.
MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240}
#: How far back to keep paging when a page comes back empty (holidays, or the start of a contract's life).
MAX_EMPTY_PAGES = 3


CRYPTO = "CRYPTO"


def session_open(exchange: str) -> str:
    """Where resampled buckets start. Crypto runs around the clock: buckets follow UTC (05:30 IST)."""
    return "09:00" if exchange == "MCX" else "05:30" if exchange == CRYPTO else "09:15"


def client_for(exchange: str) -> OpenAlgoReadClient:
    """The crypto OpenAlgo instance for CRYPTO, the main one for everything else."""
    return crypto_client() if exchange == CRYPTO else OpenAlgoReadClient()


def build_interval(base: pd.DataFrame, interval: str, exchange: str) -> pd.DataFrame:
    """Bars of `interval` from broker bars of its base interval."""
    if base.empty or INTERVALS[interval][0] == interval:
        return base
    if interval in MINUTES:
        minutes = MINUTES[interval]
        h, m = (int(x) for x in session_open(exchange).split(":"))
        offset = pd.Timedelta(minutes=(h * 60 + m) % minutes)
        out = base.resample(f"{minutes}min", label="left", closed="left", origin="start_day", offset=offset).agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        return out.dropna(subset=["open"])
    # W / M from daily bars, stamped at the period's first session.
    key = base.index.tz_localize(None).to_period("W-SUN" if interval == "W" else "M")
    g = base.groupby(key)
    out = pd.DataFrame({"ts": g.apply(lambda x: x.index[0]), "open": g["open"].first(), "high": g["high"].max(),
                        "low": g["low"].min(), "close": g["close"].last(), "volume": g["volume"].sum()})
    out = out.set_index("ts")
    out.index = pd.DatetimeIndex(out.index).tz_convert(IST).rename("ts")
    return out


def to_rows(bars: pd.DataFrame) -> list[dict[str, Any]]:
    return [{"timestamp": int(ts.timestamp() * 1000), "open": r.open, "high": r.high, "low": r.low,
             "close": r.close, "volume": float(r.volume)} for ts, r in bars.iterrows()]


def _broker_bars(client: OpenAlgoReadClient, symbol: str, exchange: str, base: str, start: date,
                 end: date, today: date | None = None) -> pd.DataFrame:
    rows = client.history(symbol, exchange, base, start.isoformat(), end.isoformat())
    bars = parse_history(rows or [])
    if base == "D" and not bars.empty:
        bars.index = bars.index.normalize()  # brokers stamp daily bars at 00:00 UTC (05:30 IST) or midnight IST
        bars = bars[~bars.index.duplicated(keep="last")]
    if base == "D" and today is not None and start <= today <= end and exchange != CRYPTO:
        bars = _with_today(client, symbol, exchange, bars, today)
    return bars


def _with_today(client: OpenAlgoReadClient, symbol: str, exchange: str, daily: pd.DataFrame,
                today: date) -> pd.DataFrame:
    """The broker's daily bar for the running session is unreliable (Dhan reports high = close and no volume):
    rebuild it from today's 5-minute bars."""
    try:
        intraday = parse_history(client.history(symbol, exchange, "5m", today.isoformat(), today.isoformat()) or [])
    except OpenAlgoError:
        return daily
    intraday = intraday[intraday.index.date == today]
    if intraday.empty:
        return daily
    bar = pd.DataFrame({"open": [intraday["open"].iloc[0]], "high": [intraday["high"].max()],
                        "low": [intraday["low"].min()], "close": [intraday["close"].iloc[-1]],
                        "volume": [intraday["volume"].sum()]},
                       index=pd.DatetimeIndex([pd.Timestamp(today, tz=IST)], name="ts"))
    return pd.concat([daily[daily.index.date != today], bar]).sort_index()


def _recorded_bars(engine, symbol: str, exchange: str, base: str, start: date, end: date) -> pd.DataFrame:
    """The recorder's copy, for contracts the broker no longer lists."""
    try:
        store = CandleStore(engine)
        lo = datetime.combine(start, datetime.min.time(), IST)
        hi = datetime.combine(end + timedelta(days=1), datetime.min.time(), IST)
        if base == "D":
            minute = store.load_or_resample(symbol, exchange, "1h", lo, hi, session_open(exchange))
            return resample(minute, "D") if not minute.empty else empty_bars()
        return store.load_or_resample(symbol, exchange, base, lo, hi, session_open(exchange))
    except Exception:
        log.debug("no recorded bars for %s %s", symbol, exchange, exc_info=True)
        return empty_bars()


def load_page(engine, client: OpenAlgoReadClient, symbol: str, exchange: str, interval: str,
              before: datetime | None, now: datetime) -> tuple[pd.DataFrame, bool, str]:
    """One page of bars ending before `before` (or now). Returns (bars, more_older_pages, source)."""
    base, days = INTERVALS[interval]
    # Resampled W/M/4h/30m/3m pages must not split a bucket across pages: end the window on the bucket's start,
    # which is `before` itself (the oldest bar already on the chart).
    end = (before - timedelta(seconds=1)).astimezone(IST).date() if before else (now + timedelta(days=1)).date()
    source = "openalgo"
    for attempt in range(MAX_EMPTY_PAGES):
        start = end - timedelta(days=days * (attempt + 1))
        bars, err = empty_bars(), None
        try:
            bars = _broker_bars(client, symbol, exchange, base, start, end, now.date())
        except OpenAlgoError as e:
            err = e
        if bars.empty:
            bars = _recorded_bars(engine, symbol, exchange, base, start, end)
            source = "recorded" if not bars.empty else source
        if bars.empty and err is not None and before is None and attempt == 0:
            raise err
        if before is not None:
            bars = bars[bars.index < before]
        if not bars.empty:
            out = build_interval(bars, interval, exchange)
            if before is not None:
                out = out[out.index < before]
            return out, True, source
    return empty_bars(), False, source


# ------------------------------------------------------------- instruments --


def _optional_rows(request: Request, sql: str, params: dict | None = None) -> list[dict[str, Any]]:
    """Rows from a desk's own table, or none when its migration hasn't been applied to this database."""
    try:
        return _rows(request, sql, params or {})
    except Exception:
        log.debug("optional query failed", exc_info=True)
        return []

_front: dict[tuple[str, date], tuple[str, str] | None] = {}
_front_lock = threading.Lock()


def _followed(request: Request, now: datetime) -> list[dict[str, Any]]:
    snap = load_snapshot(request.app.state.store)
    items: dict[tuple[str, str], dict[str, Any]] = {}

    def add(symbol: str, exchange: str, group: str, label: str | None = None, follower: str | None = None,
            underlying: str | None = None):
        k = (symbol, exchange)
        it = items.setdefault(k, {"symbol": symbol, "exchange": exchange, "group": group, "label": label or symbol,
                                  "underlying": underlying or symbol, "followed_by": []})
        if follower and follower not in it["followed_by"]:
            it["followed_by"].append(follower)

    client = None
    try:
        client = OpenAlgoReadClient()
        expiries = LiveExpiries(client)
        for desk in snap.desks.values():
            if not desk.enabled or desk.book != "intraday":
                continue
            for name in desk.watchlist:
                if desk.exchange == "MCX":
                    key = (name, now.date())
                    with _front_lock:
                        hit = _front.get(key, ...)
                    if hit is ...:
                        try:
                            t = resolve(snap, desk, name, now, expiries)
                            hit = (t.symbol, t.exchange) if t else None
                        except Exception:
                            log.warning("could not resolve %s for charts", name, exc_info=True)
                            hit = None
                        with _front_lock:
                            _front[key] = hit
                    if hit:
                        add(hit[0], hit[1], "MCX futures", f"{name} (front month)", desk.name, name)
                elif desk.instrument == "options" or desk.exchange in ("NFO", "BFO"):
                    exch, _ = exchanges_for(name)
                    group = "Indices" if exch.endswith("_INDEX") else "Stocks"
                    add(name, exch, group, None, desk.name)
                else:
                    add(name, desk.exchange, "Stocks", None, desk.name)
    finally:
        if client is not None:
            client.close()

    try:
        trend = request.app.state.store.get("trend").data
        if trend.get("enabled", True):
            for name in trend.get("symbols") or []:
                add(name, exchanges_for(name)[0], "Indices", None, "Index trend")
    except Exception:
        log.debug("no trend config", exc_info=True)

    for p in _rows(request, """
        select distinct symbol, exchange, underlying, instrument from positions
        where mode = 'live' and closed_at is null""", {}):
        add(p["symbol"], p["exchange"], "Open positions", None, "Open position", p.get("underlying"))
    for p in _optional_rows(request, "select distinct symbol, option_symbol from trd_positions where status = 'open'"):
        _, opt_ex = exchanges_for(p["symbol"])
        add(p["option_symbol"], opt_ex, "Open positions", None, "Index trend", p["symbol"])

    if crypto_configured():
        try:
            cr = request.app.state.store.get("crypto").data
            if cr.get("enabled", True):
                for name in cr.get("symbols") or []:
                    add(name, CRYPTO, "Crypto", name.removesuffix("USDFUT") + " perpetual", "Crypto desk")
        except Exception:
            log.debug("no crypto config", exc_info=True)

    if snap.longterm is not None and snap.longterm.enabled:
        for name in snap.longterm.universe:
            add(name, "NSE", "Long-term", None, "Long-term book")

    order = {"Indices": 0, "MCX futures": 1, "Crypto": 2, "Open positions": 3, "Stocks": 4, "Long-term": 5}
    return sorted(items.values(), key=lambda i: (order.get(i["group"], 9), i["symbol"]))


# ------------------------------------------------------------------- router --


def router() -> APIRouter:
    r = APIRouter(prefix="/chart")

    @r.get("/instruments")
    def instruments(request: Request):
        return _followed(request, datetime.now(IST))

    @r.get("/bars")
    def bars(request: Request, symbol: str = Query(min_length=1, max_length=60),
             exchange: str = Query(min_length=2, max_length=12),
             interval: str = Query("5m"), before: int | None = Query(None, description="epoch ms; older page")):
        if interval not in INTERVALS:
            raise HTTPException(422, f"interval must be one of {', '.join(INTERVALS)}")
        now = datetime.now(IST)
        before_dt = datetime.fromtimestamp(before / 1000, IST) if before else None
        try:
            with client_for(exchange.upper()) as client:
                page, more, source = load_page(request.app.state.engine, client, symbol.upper(), exchange.upper(),
                                               interval, before_dt, now)
        except OpenAlgoError as e:
            raise HTTPException(502, str(e)) from None
        return {"symbol": symbol.upper(), "exchange": exchange.upper(), "interval": interval, "source": source,
                "more": more, "bars": to_rows(page)}

    @r.get("/quote")
    def quote(request: Request, symbol: str = Query(min_length=1, max_length=60),
              exchange: str = Query(min_length=2, max_length=12)):
        symbol, exchange = symbol.upper(), exchange.upper()
        out: dict[str, Any] = {"symbol": symbol, "exchange": exchange, "at": datetime.now(IST).isoformat()}
        try:
            with client_for(exchange) as client:
                q = client.quotes(symbol, exchange) or {}
        except OpenAlgoError as e:
            raise HTTPException(502, str(e)) from None
        for k in ("ltp", "open", "high", "low", "prev_close", "volume", "bid", "ask", "oi"):
            v = q.get(k)
            try:
                out[k] = float(v) if v is not None else None
            except (TypeError, ValueError):
                out[k] = None
        runner = getattr(request.app.state, "runner", None)
        streamed = runner.quotes.last(symbol, exchange) if runner is not None and hasattr(runner, "quotes") else None
        if streamed:
            out["ltp"], out["streamed"] = streamed, True
        return out

    @r.websocket("/stream")
    async def stream(ws: WebSocket, symbol: str = Query(min_length=1, max_length=60),
                     exchange: str = Query(min_length=2, max_length=12)):
        """Push `{"type": "tick", "ltp", "volume", "at"}` for one symbol as OpenAlgo streams it. HTTP middleware
        does not see WebSockets, so the session cookie is checked here. Close codes: 4401 not signed in (the
        page's next REST call renews the cookie), 4503 no live stream on this server (poll /quote instead)."""
        await ws.accept()
        if ws.app.state.auth is not None and await asyncio.to_thread(_user_from_cookies, ws) is None:
            await ws.close(code=4401)
            return
        quotes = getattr(getattr(ws.app.state, "runner", None), "quotes", None)
        if quotes is None or exchange.upper() == CRYPTO:  # the stream is the Indian instance's; crypto polls /quote
            await ws.close(code=4503)
            return
        symbol, exchange = symbol.upper(), exchange.upper()
        loop = asyncio.get_running_loop()
        latest: dict[str, Any] = {}
        wake = asyncio.Event()

        def on_tick(s: str, e: str, data: dict) -> None:  # stream thread
            if s == symbol and e == exchange:
                latest["data"] = data
                loop.call_soon_threadsafe(wake.set)

        async def pump() -> None:
            await ws.send_json({"type": "hello", "connected": quotes.connected})
            ltp = quotes.last(symbol, exchange)
            if ltp:
                await ws.send_json({"type": "tick", "ltp": _price(ltp), "volume": None, "at": None})
            while True:
                await wake.wait()
                wake.clear()
                data = latest.get("data") or {}
                await ws.send_json({"type": "tick", "ltp": _price(data.get("ltp")), "volume": _num(data.get("volume")),
                                    "at": data.get("timestamp")})
                await asyncio.sleep(STREAM_MIN_GAP_S)

        async def drain() -> None:  # returns when the page goes away
            with contextlib.suppress(WebSocketDisconnect):
                while True:
                    await ws.receive_text()

        quotes.view(symbol, exchange)
        quotes.listen(on_tick)
        tasks = [asyncio.create_task(pump()), asyncio.create_task(drain())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            quotes.unlisten(on_tick)
            quotes.unview(symbol, exchange)

    @r.get("/trades")
    def trades(request: Request, symbol: str = Query(min_length=1, max_length=60),
               exchange: str = Query(min_length=2, max_length=12), underlying: str | None = None,
               days: int = Query(120, ge=1, le=3650)):
        """Trades on the charted symbol itself (`on_chart`: prices are on this chart's scale) and option trades
        written on it (`on_chart` false: placed by time, labelled with the contract and premium)."""
        symbol, exchange = symbol.upper(), exchange.upper()
        root = (underlying or symbol).upper()
        since = datetime.now(IST) - timedelta(days=days)
        out = []
        for p in _rows(request, """
            select p.id, p.decision_id, p.desk_key, p.symbol, p.exchange, p.side, p.qty, p.entry_price, p.stop,
                   p.initial_stop, p.target, p.opened_at, p.closed_at, p.exit_price, p.exit_reason, p.net_pnl,
                   p.instrument, p.underlying, p.last_price, d.setup,
                   d.features->>'index_side' as index_side, (d.features->>'index_entry')::float as index_entry,
                   (d.features->>'index_stop')::float as index_stop,
                   (d.features->>'index_target')::float as index_target
            from positions p left join decisions d on d.id = p.decision_id
            where p.mode = 'live' and (p.closed_at is null or p.opened_at >= :since)
              and ((p.symbol = :s and p.exchange = :e) or (p.instrument = 'options' and upper(p.underlying) = :u))
            order by p.opened_at""", {"s": symbol, "e": exchange, "u": root, "since": since}):
            on_chart = p["symbol"] == symbol and p["exchange"] == exchange
            out.append({**p, "source": "intraday", "on_chart": on_chart})
        for p in _optional_rows(request, """
            select id, symbol as underlying, option_symbol as symbol, qty, entry_price, entry_at as opened_at,
                   exit_at as closed_at, exit_price, exit_reason, net_pnl, entry_spot, last_price, status
            from trd_positions
            where (status = 'open' or entry_at >= :since) and (upper(symbol) = :u or option_symbol = :s)
            order by entry_at""", {"s": symbol, "u": root, "since": since}):
            on_chart = p["symbol"] == symbol
            out.append({**p, "source": "trend", "desk_key": "index-trend", "side": "BUY", "instrument": "options",
                        "on_chart": on_chart, "stop": None, "target": None})
        if exchange == CRYPTO:
            for p in _optional_rows(request, """
                select id, strategy, symbol, side, qty, entry_price, stop, initial_stop, entry_at as opened_at,
                       exit_at as closed_at, exit_price, exit_reason, net_pnl, last_price, status
                from cr_positions where symbol = :s and (status = 'open' or entry_at >= :since)
                order by entry_at""", {"s": symbol, "since": since}):
                out.append({**p, "source": "crypto", "desk_key": f"crypto-{p['strategy']}", "exchange": CRYPTO,
                            "instrument": "futures", "setup": p["strategy"], "on_chart": True, "target": None})
        return out

    return r


def _num(v: Any) -> float | None:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _price(v: Any) -> float | None:
    """The broker streams float32 prices (25332.349609375); every instrument here ticks in paise or coarser."""
    n = _num(v)
    return round(n, 2) if n is not None else None
