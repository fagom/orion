"""Checks that only matter when the underlying is a stock (stock options and stock futures).

- F&O ban: NSE bars new positions in a stock whose open interest passed 95% of its market-wide limit. The list
  is a public file NSE publishes for each trade date; a trade in a banned stock could never be placed for real.
- Results and other events: stocks gap on results and option IV collapses after them. NSE's and BSE's event
  calendars refuse automated clients, so events are caught three ways: a manual blackout list on the desk, a
  large opening gap (the day after an event), and option IV far above the stock's realised volatility (the
  market pricing in an event; checked when the chain is read).
"""

from __future__ import annotations

import logging
import math
import re
import time as _time
from datetime import date, datetime
from typing import Callable

import pandas as pd

from orion.config.schema import DeskConfig
from orion.quant.context import prior_close

log = logging.getLogger(__name__)

BAN_URL = "https://nsearchives.nseindia.com/content/fo/fo_secban.csv"
_UA = "Mozilla/5.0 (compatible; orion-paper-desk)"
_BAN_HEADER = re.compile(r"Trade Date\s+(\d{2}-[A-Za-z]{3}-\d{4})")


def parse_ban_csv(text: str) -> tuple[date | None, set[str]]:
    """NSE's fo_secban.csv: a header line naming the trade date, then 'n,SYMBOL' rows (none on a clear day)."""
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    if not lines:
        return None, set()
    m = _BAN_HEADER.search(lines[0])
    day = datetime.strptime(m.group(1).title(), "%d-%b-%Y").date() if m else None
    names = {ln.split(",", 1)[1].strip().upper() for ln in lines[1:] if "," in ln}
    return day, {n for n in names if n}


def _fetch_ban_csv() -> str:
    import httpx

    r = httpx.get(BAN_URL, headers={"User-Agent": _UA}, timeout=10)
    r.raise_for_status()
    return r.text


class NseBanList:
    """Today's F&O ban list, fetched once per trade date (a failed fetch is retried after `retry_s`)."""

    def __init__(self, fetch: Callable[[], str] = _fetch_ban_csv, retry_s: float = 600):
        self.fetch = fetch
        self.retry_s = retry_s
        self._day: date | None = None
        self._names: set[str] = set()
        self._failed_at: float | None = None
        self.error: str | None = None

    def names(self, today: date) -> set[str] | None:
        """The banned symbols for `today`, or None when today's list is unavailable."""
        if self._day == today:
            return self._names
        if self._failed_at is not None and _time.monotonic() - self._failed_at < self.retry_s:
            return None
        try:
            day, names = parse_ban_csv(self.fetch())
        except Exception as e:  # noqa: BLE001 - network or format problem: report, retry later
            self._failed_at, self.error = _time.monotonic(), f"F&O ban list fetch failed: {str(e)[:150]}"
            log.warning(self.error)
            return None
        if day != today:
            self._failed_at = _time.monotonic()
            self.error = f"F&O ban list is for {day:%d %b %Y}, not today" if day else "F&O ban list has no date"
            return None
        self._day, self._names, self._failed_at, self.error = today, names, None, None
        return names


class StaticBans:
    """Fixed ban list (tests, replays with a known list)."""

    def __init__(self, names: set[str] | None):
        self._names = names
        self.error = None if names is not None else "ban list unavailable"

    def names(self, today: date) -> set[str] | None:
        return self._names


def parse_blackouts(entries: list[str]) -> dict[str, list[date]]:
    """'RELIANCE 2027-01-16' entries -> {'RELIANCE': [date]}. Malformed entries are rejected by the config."""
    out: dict[str, list[date]] = {}
    for e in entries:
        sym, day = e.split()
        out.setdefault(sym.upper(), []).append(date.fromisoformat(day))
    return out


def blackout_reason(entries: list[str], symbol: str, today: date) -> str | None:
    """Skip the day before, the day of and the day after a listed event (results are often announced after the
    close, so the move comes the next morning)."""
    for d in parse_blackouts(entries).get(symbol.upper(), []):
        gap = (today - d).days
        # Over a weekend: Friday is the day before a Monday event, Monday the day after a Friday one.
        if abs(gap) <= 1 or (gap == 3 and today.weekday() == 0) or (gap == -3 and today.weekday() == 4):
            return f"event blackout around {d:%d %b} (desk list)"
    return None


def open_gap_pct(bars: pd.DataFrame) -> float | None:
    """Today's open against the previous session's close, in %."""
    pc = prior_close(bars)
    if pc is None or bars.empty:
        return None
    today = bars[bars.index.date == bars.index[-1].date()]
    return (float(today["open"].iloc[0]) / pc - 1) * 100 if not today.empty and pc > 0 else None


def realised_vol_pct(bars: pd.DataFrame, min_days: int = 8) -> float | None:
    """Annualised close-to-close volatility (%) from the daily closes in intraday bars; None with too few days."""
    if bars.empty:
        return None
    closes = bars["close"].groupby(bars.index.date).last()
    if len(closes) < min_days + 1:
        return None
    rets = (closes / closes.shift(1)).dropna().apply(math.log)
    return float(rets.std() * math.sqrt(252) * 100)


def pre_signal_reason(desk: DeskConfig, symbol: str, bars: pd.DataFrame, today: date,
                      bans: NseBanList | StaticBans | None) -> str | None:
    """Why a stock may not be traded today (None: it may). Called before any option is picked."""
    if desk.fo_ban_check:
        names = bans.names(today) if bans is not None else None
        if names is None:  # unknown: stand aside rather than risk a trade that could not be placed
            why = (bans.error if bans is not None else None) or "F&O ban list unavailable"
            return f"{why}; standing aside"
        if symbol.upper() in names:
            return "in the F&O ban period (no new positions allowed)"
    reason = blackout_reason(desk.event_blackouts, symbol, today)
    if reason:
        return reason
    if desk.max_open_gap_pct is not None:
        gap = open_gap_pct(bars)
        if gap is not None and abs(gap) > desk.max_open_gap_pct:
            return (f"opened {gap:+.1f}% from yesterday's close (over {desk.max_open_gap_pct:g}%): "
                    "likely results or news")
    return None


def iv_reason(desk: DeskConfig, atm_iv: float | None, rv: float | None) -> str | None:
    """Option IV far above the stock's realised volatility: the market is pricing in an event (often results),
    and IV collapses once it passes."""
    if desk.max_iv_to_rv is None or not atm_iv or not rv or rv <= 0:
        return None
    ratio = atm_iv / rv
    if ratio > desk.max_iv_to_rv:
        return (f"ATM IV {atm_iv:.1f}% is {ratio:.1f}x the stock's realised volatility {rv:.1f}% "
                f"(max {desk.max_iv_to_rv:g}x): an event is likely priced in")
    return None
