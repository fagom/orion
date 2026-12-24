"""Quote stream: message handling, freshness, and the REST fallback in market marks."""

import json
from datetime import datetime

from orion.data.quote_stream import QuoteStream
from orion.firm.market import OpenAlgoMarket


def tick(symbol="RELIANCE29DEC261240PE", exchange="NFO", ltp=22.5):
    return json.dumps({"type": "market_data", "symbol": symbol, "exchange": exchange, "mode": 2,
                       "data": {"ltp": ltp, "timestamp": 1}})


def connected_stream() -> QuoteStream:
    qs = QuoteStream("ws://unused", "key")
    qs._connected = True
    return qs


def test_tick_is_stored_and_read():
    qs = connected_stream()
    qs.handle(tick(ltp=22.5))
    assert qs.last("RELIANCE29DEC261240PE", "NFO") == 22.5


def test_no_price_when_disconnected_or_stale():
    qs = connected_stream()
    qs.handle(tick())
    qs._connected = False
    assert qs.last("RELIANCE29DEC261240PE", "NFO") is None  # a disconnected stream is never trusted
    qs._connected = True
    qs._ticks[("RELIANCE29DEC261240PE", "NFO")] = (22.5, 0.0)  # a tick from a long time ago
    assert qs.last("RELIANCE29DEC261240PE", "NFO", max_age_s=15) is None


def test_bad_messages_are_ignored():
    qs = connected_stream()
    qs.handle("not json")
    qs.handle(tick(ltp=0))  # zero price
    qs.handle(json.dumps({"type": "subscribe", "status": "partial", "subscriptions": []}))
    assert qs.last("RELIANCE29DEC261240PE", "NFO") is None


def test_watch_sets_and_reconcile_plan():
    qs = QuoteStream("ws://unused", "key")
    qs.watch([("INFY29DEC261120PE", "NFO"), ("INFY29DEC261120PE", "NFO")])
    assert qs._watch == {("INFY29DEC261120PE", "NFO")}


class FakeClient:
    def __init__(self, ltp):
        self.ltp = ltp
        self.calls = []

    def multiquotes(self, pairs):
        self.calls.append(pairs)
        return [{"symbol": s, "exchange": e, "data": {"ltp": self.ltp}} for s, e in pairs]


def test_marks_use_stream_then_rest_fallback():
    qs = connected_stream()
    qs.handle(tick(symbol="INFY29DEC261120PE", ltp=21.0))
    client = FakeClient(ltp=40.0)
    mkt = OpenAlgoMarket(client, stream=qs)
    held = [("INFY29DEC261120PE", "NFO", datetime(2026, 12, 23, 10)),
            ("RELIANCE29DEC261240PE", "NFO", datetime(2026, 12, 23, 10))]
    out = mkt.marks(held, datetime(2026, 12, 23, 11))
    assert out["INFY29DEC261120PE"] == (21.0, 21.0, 21.0)   # from the stream, no REST call for it
    assert out["RELIANCE29DEC261240PE"] == (40.0, 40.0, 40.0)  # no tick: REST
    assert client.calls == [[("RELIANCE29DEC261240PE", "NFO")]]


def test_marks_without_stream_are_rest_only():
    client = FakeClient(ltp=40.0)
    out = OpenAlgoMarket(client).marks([("X", "NSE", datetime(2026, 12, 23, 10))], datetime(2026, 12, 23, 11))
    assert out == {"X": (40.0, 40.0, 40.0)} and client.calls == [[("X", "NSE")]]


def test_chart_views_are_counted_and_merged_with_the_watch_list():
    import asyncio

    class FakeWS:
        def __init__(self):
            self.sent = []

        async def send(self, raw):
            self.sent.append(json.loads(raw))

    qs = connected_stream()
    ws = FakeWS()
    qs.watch([("A", "NFO")])
    qs.view("NIFTY", "NSE_INDEX")
    qs.view("NIFTY", "NSE_INDEX")
    asyncio.run(qs._reconcile(ws))
    assert qs._subscribed == {("A", "NFO"), ("NIFTY", "NSE_INDEX")}
    qs.unview("NIFTY", "NSE_INDEX")  # a second tab still shows it
    asyncio.run(qs._reconcile(ws))
    assert ("NIFTY", "NSE_INDEX") in qs._subscribed
    qs.unview("NIFTY", "NSE_INDEX")
    asyncio.run(qs._reconcile(ws))
    assert qs._subscribed == {("A", "NFO")}
    assert ws.sent[-1]["action"] == "unsubscribe"


def test_listeners_get_every_tick_and_a_broken_one_is_contained():
    qs = connected_stream()
    got = []

    def bad(*_):
        raise RuntimeError("boom")

    qs.listen(bad)
    qs.listen(lambda s, e, d: got.append((s, e, d["ltp"])))
    qs.handle(tick(ltp=23.0))
    assert got == [("RELIANCE29DEC261240PE", "NFO", 23.0)]
    assert qs.last("RELIANCE29DEC261240PE", "NFO") == 23.0
    qs.unlisten(bad)
    assert len(qs._listeners) == 1
