"""Fetches, keeps and serves what the market brief shows: before and during the day, or after the close.

Each source is fetched rarely, under Orion's own name, and its last good answer is stored, so a source that is
down or refuses shows older data with its time rather than nothing. Nothing here reaches the trading agents.
"""

from __future__ import annotations

import html
import json
import logging
import re
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Callable

import httpx
from sqlalchemy import Engine, text

from orion.config.schema import MarketBriefConfig
from orion.data.candles import IST
from orion.data.openalgo_client import UNAVAILABLE, OpenAlgoReadClient
from orion.firm.instruments import front_month, futures_symbol

log = logging.getLogger(__name__)

UA = "Mozilla/5.0 (compatible; orion-paper-desk)"
NSE = "https://www.nseindia.com/api/"
FEEDS = {
    "Mint": "https://www.livemint.com/rss/markets",
    "Economic Times": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "BusinessLine": "https://www.thehindubusinessline.com/markets/feeder/default.rss",
}
MAX_BYTES = 3_000_000

#: (key, label, symbol or futures root, exchange, session open)
PRICES = [
    ("gift", "GIFT Nifty", "GIFTNIFTY", "NSE_INDEX", time(6, 30)),
    ("nifty", "Nifty", "NIFTY", "NSE_INDEX", time(9, 15)),
    ("vix", "India VIX", "INDIAVIX", "NSE_INDEX", time(9, 15)),
    ("crude", "Crude oil", "CRUDEOIL", "MCX", time(9, 0)),
    ("gas", "Natural gas", "NATURALGAS", "MCX", time(9, 0)),
    ("gold", "Gold", "GOLD", "MCX", time(9, 0)),
]

#: The closing brief's indices: (key, label, symbol, exchange).
INDICES = [
    ("nifty", "Nifty", "NIFTY", "NSE_INDEX"),
    ("banknifty", "Bank Nifty", "BANKNIFTY", "NSE_INDEX"),
    ("sensex", "Sensex", "SENSEX", "BSE_INDEX"),
    ("midcap", "Midcap 100", "NIFTYMIDCAP100", "NSE_INDEX"),
    ("vix", "India VIX", "INDIAVIX", "NSE_INDEX"),
]
SECTORS = {
    "IT": "NIFTYIT", "Pharma": "NIFTYPHARMA", "Auto": "NIFTYAUTO", "Metal": "NIFTYMETAL", "FMCG": "NIFTYFMCG",
    "Energy": "NIFTYENERGY", "Realty": "NIFTYREALTY", "PSU banks": "NIFTYPSUBANK", "Private banks": "NIFTYPVTBANK",
}
CLOSE_READY = time(15, 40)  # ten minutes after the close, once the closing prices have settled
STILL_TRADING = ("crude", "gas", "gold")  # MCX runs into the evening: the closing brief keeps these prices current


def _get(url: str) -> httpx.Response:
    r = httpx.get(url, headers={"User-Agent": UA}, timeout=20, follow_redirects=True)
    r.raise_for_status()
    if len(r.content) > MAX_BYTES:
        raise ValueError("answer too large")
    return r


# ------------------------------------------------------------------ parsing


def parse_flows(rows: list[dict]) -> dict[str, Any]:
    """NSE's provisional FII/DII cash-market figures, in ₹ crore."""
    out: dict[str, Any] = {}
    for r in rows:
        who = "fii" if "FII" in str(r.get("category", "")).upper() else "dii"
        out[who] = float(str(r["netValue"]).replace(",", ""))
        out["day"] = datetime.strptime(r["date"], "%d-%b-%Y").date().isoformat()
    if not {"fii", "dii"} <= out.keys():
        raise ValueError("FII or DII figure missing")
    return out


def parse_feed(xml: str, source: str) -> list[dict[str, str]]:
    """Titles, links and times from an RSS feed. Only http(s) links are kept."""
    if "<!DOCTYPE" in xml[:2000] or "<!ENTITY" in xml:
        raise ValueError("feed declares a document type")
    out = []
    for item in ET.fromstring(xml.strip()).iter("item"):
        title = html.unescape(re.sub(r"<[^>]+>", "", item.findtext("title") or "")).strip()
        link = (item.findtext("link") or "").strip()
        try:
            at = parsedate_to_datetime(item.findtext("pubDate") or "")
        except (TypeError, ValueError):
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=IST)
        if title and re.match(r"https?://", link):
            out.append({"title": title[:200], "link": link, "source": source, "at": at.astimezone(IST).isoformat()})
    return out


#: Stories about these move the whole market, so they come before single-stock tips and lists.
_MARKET = re.compile(
    r"\b(nifty|sensex|gift nifty|rbi|repo|fed|fomc|inflation|cpi|gdp|rupee|dollar|crude|brent|opec|oil|gold|silver|"
    r"natural gas|fii|fpi|dii|vix|tariffs?|budget|bond|yields?|wall street|dow|nasdaq|s&p|nikkei|asian (?:shares|"
    r"stocks|markets)|sebi|rate (?:hike|cut)s?|sanctions|war|ceasefire|results|earnings|q[1-4])\b", re.I)


def pick_headlines(items: list[dict], n: int, now: datetime, since: datetime | None = None) -> list[dict]:
    """The newest story of each source in turn, from the last day (or `since`), without repeats;
    market-wide news first."""
    fresh = [i for i in items if (since or now - timedelta(hours=24)) <= datetime.fromisoformat(i["at"]) <= now]
    order = lambda i: (bool(_MARKET.search(i["title"])), i["at"])  # noqa: E731
    queues = {s: sorted((i for i in fresh if i["source"] == s), key=order, reverse=True)
              for s in dict.fromkeys(i["source"] for i in fresh)}
    out: list[dict] = []
    seen: set[str] = set()
    while len(out) < n and any(queues.values()):
        for q in queues.values():
            while q:
                i = q.pop(0)
                if i["title"].lower() not in seen:
                    seen.add(i["title"].lower())
                    out.append(i)
                    break
    return out[:n]


def price_row(ltp: float, closes: list[tuple[date, float]], now: datetime, opens: time) -> dict[str, Any] | None:
    """Price and its change since the close of the session before.

    While a session trades, that is the last close before today. Otherwise the price is itself the last close, so
    it is compared with the one before. The broker adds a bar for today that repeats the last price before the
    open and on holidays, so a bar dated today does not by itself mean the market has traded.
    """
    past = [c for c in closes if c[0] < now.date()]
    if ltp <= 0 or not past:
        return None
    same = lambda c: abs(ltp / c[1] - 1) < 1e-6  # noqa: E731
    trading = now.weekday() < 5 and now.time() >= opens and not same(past[-1])
    if not trading:
        last_weekday = now.date() - timedelta(days={0: 3, 6: 2}.get(now.weekday(), 1))
        if same(past[-1]) or past[-1][0] == last_weekday:
            past = past[:-1]
    return {"price": ltp, "change_pct": round((ltp / past[-1][1] - 1) * 100, 2) if past else None,
            "trading": trading}


def close_row(bars: list[dict], day: date) -> dict[str, Any] | None:
    """`day`'s close, range and change from daily bars, or None when the market did not trade that day (the
    broker then repeats the session before under today's date)."""
    rows = [(datetime.fromtimestamp(int(b["timestamp"]), IST).date(), b) for b in bars]
    if len(rows) < 2 or rows[-1][0] != day:
        return None
    now, prev = ({k: float(b[k]) for k in ("high", "low", "close")} for b in (rows[-1][1], rows[-2][1]))
    if now == prev or prev["close"] <= 0 or now["close"] <= 0:
        return None
    return {"price": now["close"], "high": now["high"], "low": now["low"],
            "change_pct": round((now["close"] / prev["close"] - 1) * 100, 2)}


def show_closing(day: date, now: datetime) -> bool:
    """The closing brief of `day` stays until 06:00 on the next weekday, so all through a weekend."""
    d = day + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return datetime.combine(day, CLOSE_READY, IST) <= now < datetime.combine(d, time(6), IST)


# ------------------------------------------------------------------ store


@dataclass(frozen=True)
class Part:
    every: timedelta
    fetch: Callable[["MarketBrief", datetime], Any]


class MarketBrief:
    def __init__(self, engine: Engine, client: OpenAlgoReadClient | None = None,
                 get: Callable[[str], httpx.Response] = _get,
                 trading_day: Callable[[date], bool] = lambda d: d.weekday() < 5):
        self.trading_day = trading_day
        self.engine, self.client, self.get = engine, client, get
        self._thread: threading.Thread | None = None

    # -- sources
    def _fetch_flows(self, now: datetime):
        return parse_flows(self.get(NSE + "fiidiiTradeReact").json())

    def _fetch_headlines(self, now: datetime):
        items, errors = [], []
        for source, url in FEEDS.items():
            try:
                items += parse_feed(self.get(url).text, source)[:40]
            except Exception as e:  # noqa: BLE001 - one feed down leaves the others
                errors.append(f"{source}: {type(e).__name__}")
        if not items:
            raise ValueError("no feed answered: " + ", ".join(errors))
        return items

    def _fetch_prices(self, now: datetime):
        if self.client is None:
            raise ValueError("no broker connection")
        out, errors = [], []
        for key, label, sym, exch, opens in PRICES:
            try:
                if exch == "MCX":
                    from orion.firm.instruments import LiveExpiries

                    exp = front_month(LiveExpiries(self.client).expiries(sym, exch, now.date()), now.date(), 3)
                    if exp is None:
                        continue
                    sym = futures_symbol(sym, exp)
                q = self.client.quotes(sym, exch)
                bars = self.client.history(sym, exch, "D", (now - timedelta(days=14)).date().isoformat(),
                                           now.date().isoformat()) or []
                closes = [(datetime.fromtimestamp(int(b["timestamp"]), IST).date(), float(b["close"])) for b in bars]
                row = price_row(float(q.get("ltp") or 0), closes, now, opens)
                if row:
                    out.append({"key": key, "label": label, **row})
            except (*UNAVAILABLE, KeyError, ValueError, TypeError) as e:
                errors.append(f"{label}: {str(e)[:60]}")
        if not out:
            raise ValueError("; ".join(errors)[:300] or "no prices")
        return out

    def _fetch_close(self, now: datetime):
        if self.client is None:
            raise ValueError("no broker connection")
        day, first = now.date(), (now - timedelta(days=14)).date()

        def row(sym: str, exch: str):
            try:
                return close_row(self.client.history(sym, exch, "D", first.isoformat(), day.isoformat()) or [], day)
            except (*UNAVAILABLE, KeyError, ValueError, TypeError) as e:
                log.warning("Market brief: no close for %s (%s)", sym, e)
                return None

        nifty = row("NIFTY", "NSE_INDEX")
        if nifty is None:  # a holiday, or the broker is down: do not ask for the rest
            raise ValueError("no Nifty close for today")
        found = [(k, label, nifty if k == "nifty" else row(sym, exch)) for k, label, sym, exch in INDICES]
        sectors = [(label, row(sym, "NSE_INDEX")) for label, sym in SECTORS.items()]
        return {"day": day.isoformat(),
                "indices": [{"key": k, "label": label, **r} for k, label, r in found if r],
                "sectors": sorted(({"label": label, "change_pct": r["change_pct"]} for label, r in sectors if r),
                                  key=lambda s: s["change_pct"], reverse=True)}

    PARTS: dict[str, Part] = {
        "close": Part(timedelta(hours=1), _fetch_close),  # once per session, see due()
        "flows": Part(timedelta(hours=2), _fetch_flows),
        "headlines": Part(timedelta(minutes=30), _fetch_headlines),
        "prices": Part(timedelta(minutes=15), _fetch_prices),
    }
    RETRY = timedelta(minutes=30)

    # -- keeping
    def rows(self) -> dict[str, dict[str, Any]]:
        with self.engine.connect() as c:
            return {r["part"]: dict(r) for r in c.execute(text("select * from market_brief")).mappings()}

    def due(self, now: datetime) -> list[str]:
        """Parts to fetch now. Quiet from 00:00 to 06:00; a failed part waits half an hour."""
        if now.hour < 6:
            return []
        have = self.rows()
        out = []
        for name, p in self.PARTS.items():
            r = have.get(name)
            if name == "close":
                done = r and r["payload"] and r["payload"]["day"] == now.date().isoformat()
                if done or now.time() < CLOSE_READY or not self.trading_day(now.date()):
                    continue
                if r and now - r["tried_at"] < self.RETRY:
                    continue
                out.append(name)
                continue
            if r is None or now - r["tried_at"] >= (max(p.every, self.RETRY) if r["error"] else p.every):
                out.append(name)
        return out

    def refresh(self, names: list[str], now: datetime) -> None:
        for name in names:
            try:
                payload, err = self.PARTS[name].fetch(self, now), None
            except Exception as e:  # noqa: BLE001 - a source being down must never disturb the firm
                payload, err = None, f"{type(e).__name__}: {e}"[:300]
                log.warning("Market brief: %s not refreshed (%s)", name, err)
            with self.engine.begin() as c:
                c.execute(text(
                    "insert into market_brief (part, payload, ok_at, tried_at, error) values (:p, cast(:j as jsonb), "
                    ":ok, :now, :e) on conflict (part) do update set tried_at = :now, error = :e, "
                    "payload = coalesce(excluded.payload, market_brief.payload), "
                    "ok_at = coalesce(excluded.ok_at, market_brief.ok_at)"),
                    {"p": name, "j": json.dumps(payload) if err is None else None,
                     "ok": now if err is None else None, "now": now, "e": err})

    def refresh_if_due(self, now: datetime) -> bool:
        """Fetch what is due, in the background. False when nothing is due or a fetch is still running."""
        if self._thread is not None and self._thread.is_alive():
            return False
        names = self.due(now)
        if not names:
            return False
        self._thread = threading.Thread(target=self.refresh, args=(names, now), name="orion-market-brief",
                                        daemon=True)
        self._thread.start()
        return True

    # -- reading
    def read(self, cfg: MarketBriefConfig, now: datetime) -> dict[str, Any]:
        have = self.rows()
        get = lambda k: (have.get(k) or {}).get("payload")  # noqa: E731
        prices, items, close = get("prices") or [], get("headlines") or [], get("close")
        closing = bool(cfg.closing and close and show_closing(date.fromisoformat(close["day"]), now))
        news = pick_headlines(items, cfg.headlines, now)
        if closing:
            prices = [{**i, "trading": False} for i in close["indices"]] + [p for p in prices
                                                                            if p["key"] in STILL_TRADING]
            since = datetime.combine(date.fromisoformat(close["day"]), time(15), IST)
            after = pick_headlines(items, cfg.headlines, now, since)
            have_it = {i["title"].lower() for i in after}
            news = (after + [i for i in news if i["title"].lower() not in have_it])[:cfg.headlines]
        return {
            "kind": "closing" if closing else "morning",
            "close": {"day": close["day"], "sectors": close["sectors"]} if closing else None,
            "prices": prices,
            "flows": get("flows"),
            "headlines": news,
            "sources": {k: {"ok_at": r["ok_at"].isoformat() if r["ok_at"] else None, "failed": bool(r["error"])}
                        for k, r in have.items()},
        }
