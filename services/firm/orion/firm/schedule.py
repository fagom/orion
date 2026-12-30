"""When things happen: each desk's session and next scan, and each agent's duty.

Pure functions of config and the clock (plus an optional trading-day check), so the
dashboard can say "Options Analyst: on duty, next scan 10:15" or "MCX desk opens
17:00" without asking the runner.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from orion.config.snapshot import Snapshot
from orion.data.candles import interval_delta


def _hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def next_trading_day(d: date, is_trading_day: Callable[[date], bool]) -> date:
    n = d + timedelta(days=1)
    for _ in range(14):
        if is_trading_day(n):
            return n
        n += timedelta(days=1)
    return n


def desk_schedule(snap: Snapshot, desk_key: str, now: datetime,
                  is_trading_day: Callable[[date, str], bool] | None = None) -> dict:
    desk = snap.desks[desk_key]
    ses = snap.session(desk_key)
    tz = now.tzinfo
    trading = (lambda d: is_trading_day(d, desk.exchange)) if is_trading_day else (lambda d: d.weekday() < 5)
    step = interval_delta(desk.timeframe)
    delay = timedelta(seconds=snap.routines.scan_delay_s)

    def at(d: date, hhmm: str) -> datetime:
        return datetime.combine(d, _hhmm(hhmm), tz)

    today_open, today_close = at(now.date(), ses.open), at(now.date(), ses.close)
    active = desk.enabled and desk.book == "intraday"
    trading_today = trading(now.date())
    in_session = active and trading_today and today_open <= now <= today_close

    if in_session:
        n = today_open + ((now - today_open) // step + 1) * step
        next_scan = n + delay if n <= today_close else None
    elif active and trading_today and now < today_open:
        next_scan = today_open + step + delay
    else:
        next_scan = None
    if active and next_scan is None:
        d = next_trading_day(now.date(), trading)
        next_scan = at(d, ses.open) + step + delay

    last_entry = at(now.date(), ses.last_entry)
    earliest = today_open + timedelta(minutes=snap.risk.no_trade_after_open_min)
    return {
        "desk_key": desk_key, "name": desk.name, "instrument": desk.instrument, "enabled": desk.enabled,
        "timeframe": desk.timeframe, "session_open": ses.open, "session_close": ses.close,
        "last_entry": ses.last_entry, "square_off": ses.square_off, "trading_day": trading_today,
        "in_session": in_session, "entries_open": in_session and earliest <= now <= last_entry,
        "next_scan_at": next_scan.isoformat() if next_scan else None,
        "watchlist": desk.watchlist, "analyst_agent": desk.analyst_agent,
    }


def agent_duty(snap: Snapshot, agent_key: str, desks: dict[str, dict], now: datetime) -> dict:
    """Which desks an agent serves, whether it is on duty, and when it next wakes."""
    a = snap.agents[agent_key]
    if not a.enabled:
        return {"duty": "disabled", "desks": [], "next": None, "note": "Disabled"}
    if a.role == "desk_analyst":
        mine = [k for k, d in desks.items() if d["analyst_agent"] == agent_key and d["enabled"]]
    elif a.role == "options_strategist":
        mine = [k for k, d in desks.items() if d["enabled"] and k in snap.desks
                and snap.desks[k].instrument == "options" and snap.desks[k].option_strategist]
    elif a.role in ("cio", "risk_officer"):  # the crypto desk escalates to neither
        mine = [k for k, d in desks.items() if d["enabled"] and not d.get("external")]
    elif a.role == "journal":
        slots = sorted({snap.routines.eod_journal_time, snap.routines.evening_journal_time})
        upcoming = [s for s in slots if datetime.combine(now.date(), _hhmm(s), now.tzinfo) > now]
        nxt = upcoming[0] if upcoming else f"tomorrow {slots[0]}"
        return {"duty": "scheduled", "desks": [], "next": nxt, "note": f"Writes trade post-mortems at {', '.join(slots)}"}
    elif a.role in ("equity_research", "portfolio_manager"):
        lt = getattr(snap, "longterm", None)
        when = f"{lt.rebalance_day} {lt.rebalance_time}" if lt is not None else "weekly"
        what = "Writes theses for the shortlist" if a.role == "equity_research" else "Builds the target portfolio"
        return {"duty": "scheduled", "desks": [], "next": when, "note": f"{what} at the weekly rebalance ({when})"}
    else:  # strategy_researcher
        when = f"{snap.research.day} {snap.research.time}"
        return {"duty": "scheduled", "desks": [], "next": when,
                "note": f"Studies the options desks and proposes tested changes every week ({when})"}
    if not mine:
        return {"duty": "unassigned", "desks": [], "next": None, "note": "No desk uses this agent"}
    live = [k for k in mine if desks[k]["in_session"]]
    scans = sorted(desks[k]["next_scan_at"] for k in (live or mine) if desks[k]["next_scan_at"])
    if live:
        note = f"On duty for {', '.join(desks[k]['name'] for k in live)}"
        if a.role == "cio":
            note += " (consulted on escalations)"
        elif a.role == "risk_officer":
            note += " (explains risk-gate blocks)"
        elif a.role == "options_strategist":
            note += " (picks the strike on option signals)"
        return {"duty": "on_duty", "desks": mine, "next": scans[0] if scans else None, "note": note}
    opens = sorted((desks[k]["session_open"], desks[k]["name"]) for k in mine)
    return {"duty": "off_duty", "desks": mine, "next": scans[0] if scans else None,
            "note": "Off duty until " + ", ".join(f"{n} opens {t}" for t, n in opens)}
