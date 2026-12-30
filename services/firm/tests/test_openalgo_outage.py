"""OpenAlgo not answering, or answering with an error, must not cost more than the one request that failed."""

from datetime import timedelta

import httpx
import pytest

from orion.config.schema import AccountGuardConfig, RecorderConfig
from orion.data.openalgo_client import OpenAlgoReadClient
from orion.data.recorder import Recorder
from orion.firm.intraday import IntradayEngine
from orion.firm.ledger import MemoryLedger, PositionRow
from orion.firm.market import OpenAlgoMarket
from orion.risk.guard import AccountGuard
from orion.settings import Settings

from .helpers import at, snapshot

NOW = at(11, 0)


def _timeout(request):
    raise httpx.ReadTimeout("The read operation timed out", request=request)


def _server_error(request):
    return httpx.Response(500, json={"status": "error", "message": "Error fetching multiquotes"})


FAILURES = pytest.mark.parametrize("answer", [_timeout, _server_error], ids=["no answer", "error answer"])


def client(answer) -> OpenAlgoReadClient:
    settings = Settings(openalgo_host="https://openalgo.test", openalgo_api_key="k")  # type: ignore[arg-type]
    return OpenAlgoReadClient(settings, transport=httpx.MockTransport(answer))


class Stream:
    """Live ticks for some symbols only."""

    def __init__(self, **prices):
        self.prices = prices

    def last(self, symbol, exchange):
        return self.prices.get(symbol)


def book(**last_prices) -> MemoryLedger:
    led = MemoryLedger(mode="live")
    for sym, last in last_prices.items():
        led.open_position(PositionRow(id=sym, desk_key="test-desk", decision_id=None, symbol=sym, exchange="NSE",
                                      side="BUY", qty=100, entry_price=1000, stop=990, target=1100,
                                      opened_at=at(10, 0), last_price=last))
    return led


def engine(led, answer, **ticks) -> IntradayEngine:
    return IntradayEngine(led, OpenAlgoMarket(client(answer), stream=Stream(**ticks)), None)


@FAILURES
def test_stops_with_a_live_price_still_trigger(answer):
    led = book(INFY=1000.0, TCS=1000.0)
    assert engine(led, answer, INFY=985.0).monitor(snapshot(), NOW) == ["INFY"]
    assert [p.symbol for p in led.open_positions()] == ["TCS"]  # no price: left open, tried again next pass


@FAILURES
def test_square_off_uses_the_last_seen_price(answer):
    led = book(INFY=1005.0, TCS=None)
    assert engine(led, answer).monitor(snapshot(), at(15, 20)) == ["INFY"]
    assert [p.symbol for p in led.open_positions()] == ["TCS"]  # never priced: wait for a quote, do not crash


@FAILURES
def test_a_halt_closes_trades_even_when_prices_fail(answer):
    led = book(INFY=880.0)  # ₹12,000 down on paper; the limit is 2% of ₹5L
    eng, snap = engine(led, answer), snapshot()
    guard = AccountGuard(client(answer), led)
    res = guard.check(AccountGuardConfig(), NOW, flatten=lambda: eng.flatten(snap, NOW), paper_capital=500_000)
    assert res.halted and res.source == "paper_pnl" and res.flattened == 1
    assert res.reading.broker_error and not led.open_positions()


@FAILURES
def test_guard_reports_the_broker_unreachable_instead_of_failing(answer):
    res = AccountGuard(client(answer), MemoryLedger()).check(AccountGuardConfig(), NOW + timedelta(minutes=1))
    assert not res.halted and res.reading.broker_error and "k" != res.reading.broker_error


def test_a_chain_snapshot_stops_at_the_first_timeout_and_keeps_what_it_has(clean_engine):
    calls = []

    def answer(request):
        calls.append(request.url.path)
        return _timeout(request) if "expiry" in request.url.path else httpx.Response(
            200, json={"status": "success", "data": {"ltp": 1}})

    cfg = RecorderConfig(option_underlyings=["NIFTY", "SENSEX"], stock_option_underlyings=[], request_spacing_s=0.05)
    res = Recorder(client(answer), clean_engine, cfg).snapshot_chains()
    assert res.snapshots == 0 and "timed out" in res.errors[0]
    assert sum("expiry" in c for c in calls) == 1  # each timeout holds up the stop checks, so do not queue more
