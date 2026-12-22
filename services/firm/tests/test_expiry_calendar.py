"""Expiry calendar: weekly vs monthly marking and MCX date parsing."""

from datetime import date

from orion.data.expiry_calendar import _kind


def row(u, e, inst="opt", exch="NFO"):
    return {"underlying": u, "exchange": exch, "instrument": inst, "expiry": e, "days_to_expiry": 0}


def test_last_expiry_of_month_is_monthly_rest_weekly():
    rows = [row("NIFTY", date(2026, 12, 22)), row("NIFTY", date(2026, 12, 29)),
            row("NIFTY", date(2027, 1, 5)), row("NIFTY", date(2027, 1, 25))]
    _kind(rows)
    assert [r["kind"] for r in rows] == ["weekly", "monthly", "weekly", "monthly"]


def test_kind_is_per_underlying_and_instrument():
    rows = [row("NIFTY", date(2026, 12, 29), "opt"), row("NIFTY", date(2026, 12, 22), "fut"),
            row("RELIANCE", date(2026, 12, 29), "opt")]
    _kind(rows)
    assert all(r["kind"] == "monthly" for r in rows)
