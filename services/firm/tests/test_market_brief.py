from __future__ import annotations

from datetime import date, datetime, time, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from orion.api.app import create_app
from orion.config.schema import DeskConfig, MarketBriefConfig
from orion.config.store import Author, ConfigStore, seed_defaults
from orion.data.candles import IST
from orion.market.brief import MarketBrief, close_row, show_closing, parse_feed, parse_flows, pick_headlines, price_row

CFG = MarketBriefConfig()


def ist(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=IST)


def test_price_change_compares_the_right_closes():
    tue, wed, thu = (date(2027, 1, 5), 100.0), (date(2027, 1, 6), 110.0), date(2027, 1, 7)
    row = lambda ltp, closes, t: price_row(ltp, closes, ist(f"2027-01-07T{t}"), time(9, 15))  # noqa: E731
    assert row(110.0, [tue, wed], "08:00") == {"price": 110.0, "change_pct": 10.0, "trading": False}
    assert row(110.0, [tue, wed, (thu, 110.0)], "08:00")["change_pct"] == 10.0  # the broker's placeholder bar
    assert row(110.0, [tue, (thu, 110.0)], "08:00")["change_pct"] == 10.0  # yesterday's bar not published yet
    assert row(110.2, [tue, wed], "08:00")["change_pct"] == 10.2  # MCX: last trade and daily close differ
    assert row(110.0, [tue, wed, (thu, 110.0)], "11:00") == {"price": 110.0, "change_pct": 10.0, "trading": False}
    assert row(121.0, [tue, wed], "11:00") == {"price": 121.0, "change_pct": 10.0, "trading": True}
    assert row(99.0, [tue, wed, (thu, 99.0)], "11:00")["change_pct"] == -10.0
    assert row(0, [tue, wed], "11:00") is None and row(110.0, [wed], "08:00")["change_pct"] is None


def test_market_news_comes_before_stock_tips():
    items = parse_feed(feed(("Up to 760% returns from these stocks", "https://a/1", "Fri, 01 Jan 2027 08:50:00 +0530"),
                            ("Rupee slips as crude rises", "https://a/2", "Fri, 01 Jan 2027 06:00:00 +0530")), "A")
    assert [i["link"] for i in pick_headlines(items, 1, ist("2027-01-01T09:00"))] == ["https://a/2"]


def feed(*items: tuple[str, str, str]) -> str:
    body = "".join(f"<item><title><![CDATA[{t}]]></title><link>{u}</link><pubDate>{d}</pubDate></item>"
                   for t, u, d in items)
    return f"<rss><channel>{body}</channel></rss>"


def test_feeds_and_headlines():
    a = parse_feed(feed(("Fed &amp; gold", "https://a/1", "Fri, 01 Jan 2027 08:00:00 +0530"),
                        ("Script", "javascript:alert(1)", "Fri, 01 Jan 2027 08:00:00 +0530"),
                        ("Old", "https://a/2", "Mon, 28 Dec 2026 08:00:00 +0530")), "A")
    b = parse_feed(feed(("FED &amp; GOLD", "https://b/1", "Fri, 01 Jan 2027 08:30:00 +0530"),
                        ("Banks", "https://b/2", "Fri, 01 Jan 2027 02:00:00 GMT")), "B")
    assert [i["title"] for i in a] == ["Fed & gold", "Old"]
    got = pick_headlines(a + b, 5, ist("2027-01-01T09:00"))
    assert [i["title"] for i in got] == ["Fed & gold", "Banks"]  # no repeat, nothing older than a day
    assert pick_headlines(a + b, 0, ist("2027-01-01T09:00")) == []
    with pytest.raises(ValueError):
        parse_feed('<!DOCTYPE x [<!ENTITY a "b">]><rss/>', "A")


def test_flows():
    rows = [{"category": "DII", "date": "31-Dec-2026", "netValue": "1,234.5"},
            {"category": "FII/FPI", "date": "31-Dec-2026", "netValue": "-987.1"}]
    assert parse_flows(rows) == {"dii": 1234.5, "fii": -987.1, "day": "2026-12-31"}
    with pytest.raises(ValueError):
        parse_flows(rows[:1])


# ------------------------------------------------------------ store ---


class Web:
    def __init__(self):
        self.down = False

    def __call__(self, url: str) -> httpx.Response:
        req = httpx.Request("GET", url)
        if self.down:
            raise httpx.ConnectError("down", request=req)
        if "fiidii" in url:
            return httpx.Response(200, request=req, json=[
                {"category": "DII", "date": "06-Jan-2027", "netValue": "10"},
                {"category": "FII/FPI", "date": "06-Jan-2027", "netValue": "-20"}])
        return httpx.Response(200, request=req, text=feed(("Hi", "https://x/1", "Thu, 07 Jan 2027 09:00:00 +0530")))


@pytest.mark.db
def test_a_source_that_goes_down_keeps_its_last_answer(clean_engine):
    web = Web()
    brief, now = MarketBrief(clean_engine, None, web), ist("2027-01-07T10:00")
    assert brief.due(ist("2027-01-07T05:00")) == []
    assert set(brief.due(now)) == {"flows", "headlines", "prices"}
    brief.refresh(brief.due(now), now)
    got = brief.read(CFG, now)
    assert got["flows"]["fii"] == -20 and got["headlines"][0]["title"] == "Hi" and got["prices"] == []
    assert got["sources"]["prices"]["failed"]  # no broker in this test
    assert brief.due(now + timedelta(minutes=10)) == []

    web.down = True
    brief.refresh(["flows"], now + timedelta(hours=9))
    row = brief.rows()["flows"]
    assert row["error"] and row["ok_at"] == now and row["payload"]["fii"] == -20


@pytest.mark.db
def test_api_serves_the_brief_and_can_be_switched_off(clean_engine):
    store = ConfigStore(clean_engine)
    seed_defaults(store)
    with TestClient(create_app(clean_engine, run_firm=False)) as c:
        assert c.get("/api/market-brief").json() == {
            "kind": "morning", "close": None, "prices": [], "flows": None, "headlines": [], "sources": {}}
        doc = store.get("market_brief")
        store.save("market_brief", "default", {**doc.data, "enabled": False}, base_version=doc.version,
                   author=Author("user"))
        assert c.get("/api/market-brief").json() is None


# ------------------------------------------------------------ after the close ---


def bar(day: str, high: float, low: float, close: float) -> dict:
    return {"timestamp": int(ist(f"{day}T05:30").timestamp()), "high": high, "low": low, "close": close}


def test_close_row_needs_a_session_today():
    wed, thu = bar("2027-01-06", 101, 99, 100), bar("2027-01-07", 103, 100, 102)
    assert close_row([wed, thu], date(2027, 1, 7)) == {"price": 102, "high": 103, "low": 100, "change_pct": 2.0}
    assert close_row([wed, thu], date(2027, 1, 8)) is None  # today's bar is missing
    assert close_row([wed, {**wed, "timestamp": thu["timestamp"]}], date(2027, 1, 7)) is None  # a holiday's repeat


def test_closing_brief_stays_until_the_next_weekday_morning():
    fri = date(2027, 1, 8)
    for t, on in (("2027-01-08T15:39", False), ("2027-01-08T15:40", True), ("2027-01-10T12:00", True),
                  ("2027-01-11T05:59", True), ("2027-01-11T06:00", False)):
        assert show_closing(fri, ist(t)) is on, t


class Broker:
    def __init__(self):
        self.calls = 0

    def history(self, sym, exch, interval, start, end):
        self.calls += 1
        up = {"NIFTYIT": 103, "NIFTYMETAL": 95}.get(sym, 101)
        return [bar("2027-01-06", 101, 99, 100), bar("2027-01-07", 110, 90, up)]


@pytest.mark.db
def test_closing_brief_replaces_the_morning_one_after_the_close(clean_engine):
    broker = Broker()
    brief = MarketBrief(clean_engine, broker, Web(), trading_day=lambda d: d != date(2027, 1, 8))
    assert "close" not in brief.due(ist("2027-01-07T15:39")) and "close" not in brief.due(ist("2027-01-08T16:00"))
    now = ist("2027-01-07T15:41")
    assert "close" in brief.due(now)
    brief.refresh(["close", "headlines"], now)
    assert broker.calls == 14 and "close" not in brief.due(now + timedelta(hours=2))  # once per session
    got = brief.read(CFG, now)
    assert got["kind"] == "closing" and got["close"]["day"] == "2027-01-07"
    assert [s["label"] for s in got["close"]["sectors"]][0] == "IT" and got["close"]["sectors"][-1]["label"] == "Metal"
    assert [p["key"] for p in got["prices"]] == ["nifty", "banknifty", "sensex", "midcap", "vix"]
    assert got["headlines"][0]["title"] == "Hi"  # nothing since the close yet: the day's news fills in
    assert brief.read(CFG, ist("2027-01-08T06:00"))["kind"] == "morning"
    assert brief.read(CFG.model_copy(update={"closing": False}), now)["kind"] == "morning"
