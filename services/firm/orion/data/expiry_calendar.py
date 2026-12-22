"""Every listed expiry, for the expiry calendar page.

NFO (indices and stocks): one live NSE F&O bhavcopy. Its rows list every future and option contract
with its expiry, so this gives full coverage without guessing underlyings.

MCX: OpenAlgo has no full listing and its search caps at 500 rows, so MCX uses a fixed list of
commodity names, each asked for its expiries from OpenAlgo's expiry endpoint.

Results are cached per day in memory.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

import httpx

from orion.data.openalgo_client import OpenAlgoError, OpenAlgoReadClient
from orion.swing.bhav import HEADERS, parse, urls

log = logging.getLogger("orion.data.expiry_calendar")

#: BSE index derivatives (BFO). NSE's bhavcopy doesn't carry them, so they come from OpenAlgo's expiry endpoint.
BFO_NAMES = ["SENSEX", "BANKEX"]
MCX_NAMES = ["CRUDEOIL", "CRUDEOILM", "NATURALGAS", "NATURALGASM", "GOLD", "GOLDM", "GOLDPETAL",
             "SILVER", "SILVERM", "SILVERMIC", "COPPER", "ZINC", "ALUMINIUM", "LEAD", "NICKEL"]

_cache: dict[date, list[dict]] = {}


def _kind(rows: list[dict]) -> None:
    """Mark the last expiry of each (underlying, exchange, instrument, month) as monthly, the rest weekly."""
    last: dict[tuple, date] = {}
    for r in rows:
        k = (r["underlying"], r["exchange"], r["instrument"], r["expiry"].year, r["expiry"].month)
        last[k] = max(last.get(k, r["expiry"]), r["expiry"])
    for r in rows:
        k = (r["underlying"], r["exchange"], r["instrument"], r["expiry"].year, r["expiry"].month)
        r["kind"] = "monthly" if r["expiry"] == last[k] else "weekly"


def nfo_rows(d: date, client: httpx.Client | None = None) -> list[dict]:
    """Every NFO future and option expiry in the bhavcopy published for `d` (or the latest one before it)."""
    own = client is None
    c = client or httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True)
    try:
        for back in range(5):  # walk back over weekends and holidays
            day = d - timedelta(days=back)
            for u in urls(day):
                r = c.get(u)
                if r.status_code == 200 and r.content[:2] == b"PK":
                    x = parse(r.content, day, max_dte=10_000, band=1e9)
                    x = x.drop_duplicates(["sym", "inst", "expiry"])
                    return [{"underlying": s, "exchange": "NFO", "instrument": "fut" if i == "FUT" else "opt",
                             "expiry": e, "days_to_expiry": (e - d).days}
                            for s, i, e in zip(x.sym, x.inst, x.expiry)]
        return []
    finally:
        if own:
            c.close()


def openalgo_rows(d: date, client: OpenAlgoReadClient, exchange: str, names: list[str]) -> list[dict]:
    """Expiries for a fixed list of names on one exchange, from OpenAlgo's expiry endpoint."""
    out: list[dict] = []
    for name in names:
        for itype, label in (("futures", "fut"), ("options", "opt")):
            try:
                exps = client.call("expiry", {"symbol": name, "exchange": exchange, "instrumenttype": itype}) or []
            except OpenAlgoError as e:
                log.warning("%s expiry %s/%s: %s", exchange, name, itype, e)
                continue
            for s in exps:
                e = datetime.strptime(str(s).upper(), "%d-%b-%y").date()
                out.append({"underlying": name, "exchange": exchange, "instrument": label, "expiry": e,
                            "days_to_expiry": (e - d).days})
    return out


def calendar(d: date, client: OpenAlgoReadClient) -> list[dict]:
    """All expiries from today on, with weekly/monthly kind. Cached per day."""
    if d not in _cache:
        rows = (nfo_rows(d) + openalgo_rows(d, client, "BFO", BFO_NAMES)
                + openalgo_rows(d, client, "MCX", MCX_NAMES))
        rows = [r for r in rows if r["days_to_expiry"] >= 0]
        rows.sort(key=lambda r: (r["expiry"], r["exchange"], r["underlying"], r["instrument"]))
        _kind(rows)
        _cache.clear()  # keep only today's
        _cache[d] = rows
    return _cache[d]
