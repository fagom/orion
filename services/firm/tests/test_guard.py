"""Account guard: the daily hard stop, plus the runner's recorder catch-up rule."""

from datetime import datetime, timedelta

import pytest

from orion.config.schema import AccountGuardConfig
from orion.config.snapshot import Session
from orion.data.candles import IST
from orion.data.openalgo_client import OpenAlgoError
from orion.firm.ledger import MemoryLedger, PositionRow
from orion.firm.runner import recording_due
from orion.risk.gate import ProposedTrade, evaluate
from orion.risk.guard import AccountGuard, GuardReading, breach, loss_limit, paper_limit

from .helpers import at, snapshot

NOW = at(11, 0)


class Funds:
    def __init__(self, available="500000", utilised="0", collateral="0", realized="0", unrealized="0", fail=False):
        self.f = {"availablecash": available, "utiliseddebits": utilised, "collateral": collateral,
                  "m2mrealized": realized, "m2munrealized": unrealized}
        self.fail = fail

    def call(self, endpoint, payload=None):
        assert endpoint == "funds"
        if self.fail:
            raise OpenAlgoError("funds", 500, "broker down")
        return self.f


def losing_ledger(loss: float) -> MemoryLedger:
    led = MemoryLedger(mode="live")
    led.open_position(PositionRow(id="p1", desk_key="d", decision_id=None, symbol="INFY", exchange="NSE", side="BUY",
                                  qty=100, entry_price=1000, stop=900, target=1100, opened_at=at(10, 0),
                                  last_price=1000 - loss / 100))
    return led


def test_limit_is_the_smaller_of_amount_and_percent():
    cfg = AccountGuardConfig(broker_loss_limit_inr=20_000, broker_loss_limit_pct_of_balance=2.0)
    assert loss_limit(cfg, 500_000) == 10_000      # 2% of 5L is tighter
    assert loss_limit(cfg, 5_000_000) == 20_000    # the ₹ amount is tighter
    assert loss_limit(cfg, None) == 20_000         # broker unknown: ₹ amount only
    assert paper_limit(cfg, 2_000_000) == 40_000   # paper: 2% of the paper desks' capital
    # A small real account must not shrink the paper limit (₹34.6k balance vs ₹20L paper capital).
    assert loss_limit(cfg, 34_596) == pytest.approx(691.92) and paper_limit(cfg, 2_000_000) == 40_000


@pytest.mark.parametrize("reading,source", [
    (GuardReading(500_000, 0, 0, -10_500, 0), "broker_pnl"),
    (GuardReading(500_000, 0, 0, -100, -40_000), "paper_pnl"),
    (GuardReading(4_000, 0, 0, 0, 0), "cash_floor"),
])
def test_each_rule_trips(reading, source):
    cfg = AccountGuardConfig(min_available_cash_inr=5_000)
    assert breach(cfg, reading, 2_000_000)[0] == source


def test_no_breach_and_disabled_sources():
    cfg = AccountGuardConfig(watch_broker_pnl=False)
    assert breach(cfg, GuardReading(500_000, 0, 0, -50_000, -100), 2_000_000) is None
    small_account = GuardReading(34_596, 0, 0, 0, -5_000)  # a normal paper loss on a small real account
    assert breach(AccountGuardConfig(), small_account, 2_000_000) is None


def test_paper_loss_halts_once_and_flattens():
    led = losing_ledger(12_000)  # paper limit: 2% of 5L paper capital = 10k
    closed = []
    guard = AccountGuard(Funds(), led)
    res = guard.check(AccountGuardConfig(), NOW, flatten=lambda: closed.append("p1") or ["p1"], paper_capital=500_000)
    assert res.halted and res.source == "paper_pnl" and res.flattened == 1 and closed == ["p1"]
    assert led.day_halt(NOW.date())
    again = guard.check(AccountGuardConfig(), NOW + timedelta(seconds=30), flatten=lambda: pytest.fail("re-flatten"),
                        paper_capital=500_000)
    assert not again.halted and again.already_halted


def test_broker_loss_halts_even_with_a_flat_paper_book():
    res = AccountGuard(Funds(realized="-7000", unrealized="-4000"), MemoryLedger()).check(AccountGuardConfig(), NOW)
    assert res.halted and res.source == "broker_pnl" and res.reading.broker_day_pnl == -11_000


def test_resume_is_not_re_halted_the_same_day():
    led = losing_ledger(12_000)
    guard = AccountGuard(Funds(), led)
    assert guard.check(AccountGuardConfig(), NOW, paper_capital=500_000).halted
    assert led.resume_day(NOW.date(), "board", NOW)
    assert led.day_halt(NOW.date()) is None
    assert not guard.check(AccountGuardConfig(), NOW + timedelta(minutes=1), paper_capital=500_000).halted


def test_broker_unreachable_records_error_and_still_watches_paper():
    res = AccountGuard(Funds(fail=True), losing_ledger(25_000)).check(AccountGuardConfig(), NOW, paper_capital=1_000_000)
    assert res.reading.broker_error and res.halted and res.source == "paper_pnl"  # paper limit 20k


def test_halt_blocks_new_entries_at_the_gate():
    snap = snapshot()
    from orion.risk.gate import BookState
    book = BookState(1_000_000, [], 0, 0, None)
    trade = ProposedTrade("INFY", "BUY", 10, 1000, 990)
    ses = Session("09:15", "15:30", "15:00", "15:15")
    r = evaluate(trade, book, snap.risk, snap.firm, ses, NOW, halt_reason="paper loss limit")
    assert r.action == "block" and r.checks["day_halt"] is False
    assert evaluate(trade, book, snap.risk, snap.firm, ses, NOW).action == "allow"


def test_recording_due_catches_up_after_a_missed_evening():
    tue_late = datetime(2026, 12, 1, 23, 58, tzinfo=IST)
    wed_morning = datetime(2026, 12, 2, 9, 0, tzinfo=IST)
    assert recording_due(wed_morning, "23:58", None)
    assert recording_due(wed_morning, "23:58", tue_late - timedelta(days=1))   # Monday's run only: Tuesday missed
    assert not recording_due(wed_morning, "23:58", tue_late)                   # Tuesday recorded
    sat = datetime(2026, 12, 5, 12, 0, tzinfo=IST)
    fri = datetime(2026, 12, 4, 23, 58, tzinfo=IST)
    assert not recording_due(sat, "23:58", fri)                                # weekends have no slot


def test_account_is_watched_through_exchange_hours_not_desk_hours():
    from datetime import date as _date

    from orion.risk.guard import account_watch_due
    cfg = AccountGuardConfig()
    every_day = lambda d, ex: True  # noqa: E731
    at = lambda h, m: datetime(2026, 12, 2, h, m, tzinfo=IST)  # noqa: E731
    assert account_watch_due(cfg, at(16, 10), every_day)      # between NSE close and the MCX desk
    assert account_watch_due(cfg, at(22, 45), every_day)      # MCX evening
    assert not account_watch_due(cfg, at(8, 30), every_day)
    assert not account_watch_due(cfg, at(23, 45), every_day)
    mcx_only = lambda d, ex: ex == "MCX"  # noqa: E731 - NSE holiday, MCX evening session open
    assert account_watch_due(cfg, at(18, 0), mcx_only)
    assert not account_watch_due(cfg, at(18, 0), lambda d, ex: False)
    assert _date  # noqa: B018
