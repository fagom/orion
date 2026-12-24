from datetime import timedelta

import pytest

from orion.config.schema import FirmConfig, RiskConfig
from orion.config.snapshot import Session
from orion.risk.gate import BookState, OpenPosition, ProposedTrade, evaluate

from .helpers import at

RISK = RiskConfig()  # 5 positions, 0.5% risk, 20% symbol, 40% sector, 2% daily loss, 12 trades, 5 min cooldown
FIRM = FirmConfig()
CAPITAL = 1_000_000
NOW = at(10, 30)
SES = Session(open="09:15", close="15:30", last_entry="15:00", square_off="15:15")


def book(**kw):
    base = dict(capital=CAPITAL, open_positions=[], realized_pnl_today=0.0, trades_today=0, last_entry_at=None)
    return BookState(**{**base, **kw})


def trade(symbol="INFY", qty=100, entry=1000.0, stop=990.0, side="BUY"):
    return ProposedTrade(symbol, side, qty, entry, stop)


def test_clean_trade_is_allowed():
    r = evaluate(trade(), book(), RISK, FIRM, SES, NOW)
    assert r.action == "allow" and r.qty == 100 and all(r.checks.values())


@pytest.mark.parametrize(
    "kw,check",
    [
        ({"firm": FirmConfig(trading_enabled=False)}, "kill_switch"),
        ({"now": at(9, 17)}, "time_window"),
        ({"now": at(15, 5)}, "time_window"),
        ({"book": book(realized_pnl_today=-20_000)}, "daily_loss"),
        ({"book": book(trades_today=12)}, "max_trades"),
        ({"book": book(open_positions=[OpenPosition(s, "BUY", 1, 10, 10) for s in "ABCDE"])}, "max_positions"),
        ({"book": book(last_entry_at=NOW - timedelta(minutes=2))}, "cooldown"),
        ({"book": book(open_positions=[OpenPosition("INFY", "BUY", 1, 10, 10)])}, "duplicate"),
    ],
)
def test_blocks(kw, check):
    r = evaluate(trade(), kw.get("book", book()), RISK, kw.get("firm", FIRM), SES, kw.get("now", NOW))
    assert r.action == "block" and r.qty == 0 and r.checks[check] is False


def test_unrealized_loss_counts_toward_daily_limit():
    losing = OpenPosition("TCS", "BUY", 1000, 4000, 3985)  # -15,000 open
    r = evaluate(trade(), book(open_positions=[losing], realized_pnl_today=-6_000), RISK, FIRM, SES, NOW)
    assert r.action == "block" and r.checks["daily_loss"] is False


def test_oversized_trade_is_reduced_never_increased():
    r = evaluate(trade(qty=10_000), book(), RISK, FIRM, SES, NOW)
    assert r.action == "reduce"
    assert r.qty == 200  # notional cap 200,000 / 1000 binds before risk cap 5000 / 10 = 500
    r2 = evaluate(trade(qty=50), book(), RISK, FIRM, SES, NOW)
    assert r2.qty == 50


def test_sector_cap_counts_open_positions_in_same_sector():
    banks = [OpenPosition("HDFCBANK", "BUY", 200, 1000, 1000), OpenPosition("ICICIBANK", "BUY", 190, 1000, 1000)]
    loose = RiskConfig(max_positions_per_group=3)
    r = evaluate(trade(symbol="SBIN", qty=200, entry=1000, stop=990), book(open_positions=banks), loose, FIRM, SES, NOW)
    assert r.action == "reduce" and r.qty == 10  # 400,000 cap - 390,000 used


def test_sector_full_blocks():
    banks = [OpenPosition("HDFCBANK", "BUY", 400, 1000, 1000)]
    loose = RiskConfig(max_positions_per_group=3)  # the notional cap, not the position count, blocks here
    r = evaluate(trade(symbol="SBIN"), book(open_positions=banks), loose, FIRM, SES, NOW)
    assert r.action == "block" and r.checks["min_size"] is False


def test_cooldown_message_uses_market_time_even_for_utc_timestamps():
    from datetime import timezone
    last_utc = (NOW - timedelta(minutes=2)).astimezone(timezone.utc)
    r = evaluate(trade(), book(last_entry_at=last_utc), RISK, FIRM, SES, NOW)
    assert "10:28" in r.reasons[-1]


# ---------------------------------------------------------------- futures ---

CRUDE = dict(symbol="CRUDEOIL18DEC26FUT", side="BUY", entry=8000.0, stop=7960.0, multiplier=100.0,
             instrument="futures", group="energy")


def test_futures_risk_uses_the_multiplier():
    # 40 points x 100 = ₹4,000 per lot at the stop; 0.5% of 10L = ₹5,000 -> 1 lot
    r = evaluate(ProposedTrade(qty=3, **CRUDE), book(), RISK, FIRM, SES, NOW)
    assert r.action == "reduce" and r.qty == 1 and "lots" in r.reasons[0]


def test_futures_notional_cap_allows_leverage_but_limits_it():
    tight = dict(CRUDE, stop=7995.0)  # ₹500 risk per lot -> risk cap 10 lots
    r = evaluate(ProposedTrade(qty=10, **tight), book(), RISK, FIRM, SES, NOW)
    # 150% of 10L = 15L notional; one lot = 8L -> 1 lot (max lots 5 would allow more)
    assert r.qty == 1 and r.checks["notional"]


def test_futures_group_cap_counts_open_energy_positions():
    gas = OpenPosition("NATURALGAS28DEC26FUT", "BUY", 6, 300.0, 300.0, 1250.0, "energy")  # 22.5L notional
    trade = ProposedTrade(qty=1, **dict(CRUDE, stop=7995.0))  # one lot = 8L notional
    loose = RiskConfig(max_positions_per_group=3)  # the notional cap, not the position count, blocks here
    r = evaluate(trade, book(open_positions=[gas]), loose, FIRM, SES, NOW)
    # energy cap 300% of 10L = 30L; 22.5L used leaves 7.5L, less than one lot
    assert r.action == "block" and r.checks["sector_exposure"] is True and r.checks["min_size"] is False
    metals = OpenPosition("GOLDM04DEC26FUT", "BUY", 6, 13000.0, 13000.0, 10.0, "precious_metals")
    assert evaluate(trade, book(open_positions=[metals]), RISK, FIRM, SES, NOW).action == "allow"


def test_desk_session_sets_the_entry_window():
    mcx = Session(open="09:00", close="23:30", last_entry="22:45", square_off="23:15")
    trade = ProposedTrade(qty=1, **dict(CRUDE, stop=7995.0))
    assert evaluate(trade, book(), RISK, FIRM, mcx, at(21, 0)).action == "allow"
    assert evaluate(trade, book(), RISK, FIRM, mcx, at(23, 0)).checks["time_window"] is False
    assert evaluate(trade, book(), RISK, FIRM, SES, at(21, 0)).checks["time_window"] is False


def test_second_position_in_same_group_is_blocked():
    gold = [OpenPosition("GOLDM05JAN27FUT", "SELL", 1, 125_600, 125_600, 10, "precious_metals")]
    silver = ProposedTrade("SILVERM26FEB27FUT", "SELL", 1, 155_841, 157_197, 5, "futures", "precious_metals")
    r = evaluate(silver, book(open_positions=gold), RiskConfig(max_positions_per_group=1), FIRM, SES, NOW)
    assert r.action == "block" and r.checks["group_position"] is False and "GOLDM05JAN27FUT" in r.reasons[-1]


def test_other_group_is_not_blocked_by_group_limit():
    gold = [OpenPosition("GOLDM05JAN27FUT", "SELL", 1, 125_600, 125_600, 10, "precious_metals")]
    crude = ProposedTrade("CRUDEOIL18DEC26FUT", "SELL", 1, 7675, 7742, 100, "futures", "energy")
    strict = RiskConfig(max_positions_per_group=1)
    r = evaluate(crude, book(open_positions=gold, capital=1_500_000), strict, FIRM, SES, NOW)
    assert r.action == "allow" and r.checks["group_position"]


def test_desk_stops_after_max_losing_trades():
    r = evaluate(trade(), book(losses_today=2), RISK, FIRM, SES, NOW)
    assert r.action == "block" and r.checks["desk_losses"] is False
    assert evaluate(trade(), book(losses_today=1), RISK, FIRM, SES, NOW).action == "allow"


def option(qty=1, entry=1000.0, stop=600.0, multiplier=4.39):  # ~₹1,756 to the stop per lot, like a GOLDM option
    return ProposedTrade("GOLDM29DEC26123500PE", "BUY", qty, entry, stop, multiplier, "options", "metals")


@pytest.mark.parametrize("allowance,action,qty", [(0.0, "block", 0), (1.0, "allow", 1), (0.5, "block", 0)])
def test_one_lot_allowance(allowance, action, qty):
    # ₹3L desk at 0.5% risk = ₹1,500 budget; one lot risks ₹1,756 (0.59%)
    r = evaluate(option(), book(capital=300_000), RISK, FIRM, SES, NOW, one_lot_max_risk_pct=allowance)
    assert (r.action, r.qty) == (action, qty)
    if action == "allow":
        assert any("one-lot allowance" in x for x in r.reasons)


def test_one_lot_allowance_never_adds_a_second_lot_or_touches_equity():
    r = evaluate(option(qty=3), book(capital=300_000), RISK, FIRM, SES, NOW, one_lot_max_risk_pct=1.0)
    assert (r.action, r.qty) == ("reduce", 1)
    r = evaluate(trade(qty=1, entry=10_000, stop=8_000), book(capital=300_000), RISK, FIRM, SES, NOW,
                 one_lot_max_risk_pct=1.0)
    assert r.action == "block"
