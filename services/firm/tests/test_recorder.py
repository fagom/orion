from datetime import date

import pytest
from sqlalchemy import text

from orion.config.schema import RecorderConfig
from orion.data.openalgo_client import OpenAlgoError
from orion.data.recorder import Recorder, compact_expiry, expiry_date

pytestmark = pytest.mark.db

TODAY = date(2026, 12, 2)


def bar(ts: str, px: float = 100.0) -> dict:
    return {"timestamp": ts, "open": px, "high": px + 1, "low": px - 1, "close": px, "volume": 10}


class FakeClient:
    def __init__(self, missing: set[str] = frozenset()):
        self.history_calls: list[tuple] = []
        self.missing = missing

    def call(self, endpoint, payload):
        if endpoint == "expiry":
            if payload["exchange"] == "MCX":
                return ["19-JAN-27", "18-DEC-26", "19-FEB-27"]  # unsorted on purpose
            return ["15-DEC-26", "08-DEC-26"]
        if endpoint == "optionchain":
            assert payload["expiry_date"] in ("08DEC26", "15DEC26")
            exp = payload["expiry_date"]
            return {"status": "success", "underlying_ltp": 25893.25, "atm_strike": 25900.0, "forward_price": 25910,
                    "chain": [{"strike": k, "ce": {"symbol": f"NIFTY{exp}{k}CE", "implied_volatility": 15.4},
                               "pe": {"symbol": f"NIFTY{exp}{k}PE"}} for k in (25850, 25900, 25950)]}
        raise AssertionError(endpoint)

    def history(self, symbol, exchange, interval, start, end):
        self.history_calls.append((symbol, exchange, interval, start, end))
        if symbol in self.missing:
            raise OpenAlgoError("history", 400, f"Symbol '{symbol}' not found")
        return [bar("2026-12-01 09:15:00+05:30"), bar("2026-12-01 09:20:00+05:30", 101)]


CFG = RecorderConfig(option_underlyings=["NIFTY"], option_expiries=1, strikes_each_side=2,
                     futures=["CRUDEOIL"], futures_months=2, intervals=["5m"], request_spacing_s=0.05,
                     mcx_option_underlyings=[])


def test_expiry_formats():
    assert compact_expiry("08-DEC-26") == "08DEC26"
    assert expiry_date("08-DEC-26") == date(2026, 12, 8) == expiry_date("08DEC26")


def test_eod_records_index_chain_strikes_and_front_futures(clean_engine):
    with clean_engine.begin() as c:
        c.execute(text("truncate chain_snapshots, recorder_runs"))
    client = FakeClient()
    res = Recorder(client, clean_engine, CFG).record_eod(TODAY)
    symbols = [s for s, *_ in client.history_calls]
    assert symbols[0] == "NIFTY"  # the underlying index
    assert {s for s in symbols if s.endswith(("CE", "PE"))} == {
        f"NIFTY08DEC26{k}{t}" for k in (25850, 25900, 25950) for t in ("CE", "PE")}  # nearest expiry only
    assert [s for s in symbols if s.endswith("FUT")] == ["CRUDEOIL18DEC26FUT", "CRUDEOIL19JAN27FUT"]  # by date
    assert res.contracts == 1 + 6 + 2 and res.snapshots == 1 and not res.errors
    assert client.history_calls[0][3] == "2026-10-18"  # new contract: lookback_days_new (45)
    assert client.history_calls[0][4] == "2026-12-03"  # end date is exclusive on some brokers
    with clean_engine.connect() as c:
        snap = c.execute(text("select expiry, atm_strike, jsonb_array_length(chain) n from chain_snapshots")).one()
        run = c.execute(text("select kind, contracts, finished_at from recorder_runs")).one()
    assert snap.expiry == date(2026, 12, 8) and float(snap.atm_strike) == 25900 and snap.n == 3
    assert run.kind == "eod" and run.contracts == 9 and run.finished_at is not None


def test_known_contracts_only_fetch_from_last_bar(clean_engine):
    Recorder(FakeClient(), clean_engine, CFG).record_eod(TODAY)
    second = FakeClient()
    Recorder(second, clean_engine, CFG).record_eod(TODAY)
    assert {start for *_, start, _ in second.history_calls} == {"2026-12-01"}


def test_one_missing_contract_does_not_stop_the_run(clean_engine):
    client = FakeClient(missing={"NIFTY08DEC2625900CE"})
    res = Recorder(client, clean_engine, CFG).record_eod(TODAY)
    assert res.contracts == 8 and len(res.errors) == 1 and "NIFTY08DEC2625900CE" in res.errors[0]


def test_chain_snapshot_takes_nearest_expiry(clean_engine):
    with clean_engine.begin() as c:
        c.execute(text("truncate chain_snapshots"))
    res = Recorder(FakeClient(), clean_engine, CFG).snapshot_chains()
    assert res.snapshots == 1
    with clean_engine.connect() as c:
        assert c.execute(text("select expiry from chain_snapshots")).scalar_one() == date(2026, 12, 8)


def test_latest_chain_summary_endpoint(clean_engine):
    import json as _json
    from fastapi.testclient import TestClient
    from orion.api.app import create_app

    chain = [{"strike": k, "ce": {"oi": ce, "ltp": 100, "implied_volatility": 15.5},
              "pe": {"oi": pe, "ltp": 90, "implied_volatility": 16.0}}
             for k, ce, pe in [(25600, 100, 300), (25650, 200, 200), (25700, 500, 50)]]
    with clean_engine.begin() as c:
        c.execute(text("insert into chain_snapshots (underlying, exchange, expiry, underlying_ltp, atm_strike, chain) "
                       "values ('NIFTY', 'NFO', '2026-12-08', 25645.55, 25650, cast(:c as jsonb))"),
                  {"c": _json.dumps(chain)})
    with TestClient(create_app(clean_engine, run_firm=False)) as client:
        data = client.get("/api/chains/latest").json()
    n = data["chains"][0]
    assert n["underlying"] == "NIFTY" and n["strikes"] == 3
    assert n["pcr_oi"] == round(550 / 800, 2)
    assert n["max_call_oi_strike"] == 25700 and n["max_put_oi_strike"] == 25600
    assert n["atm_ce_iv"] == 15.5 and data["snapshots_today"] >= 0


def test_chain_snapshots_align_to_clock_slots():
    from datetime import datetime as dt
    from orion.data.candles import IST as _IST
    from orion.firm.runner import chain_slot

    open_ = dt(2026, 12, 2, 9, 15, tzinfo=_IST)
    assert chain_slot(open_, dt(2026, 12, 2, 9, 15, 2, tzinfo=_IST), 15) == open_
    assert chain_slot(open_, dt(2026, 12, 2, 9, 29, 59, tzinfo=_IST), 15) == open_
    assert chain_slot(open_, dt(2026, 12, 2, 9, 30, 1, tzinfo=_IST), 15).strftime("%H:%M") == "09:30"
    assert chain_slot(open_, dt(2026, 12, 2, 9, 52, tzinfo=_IST), 5).strftime("%H:%M") == "09:50"
