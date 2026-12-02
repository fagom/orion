"""Options Strategist and the MCX options desk: chain metrics and filters, the rule pick, minis, the agent's
choice/skip/fallback inside the engine, one lot per trade, MCX resolve, MCX option charges, seeding, recording."""

from datetime import date, datetime, timedelta

import pytest

from orion.config.defaults import default_agents, default_desks
from orion.config.schema import PaperBrokerConfig, RiskConfig
from orion.firm.instruments import resolve
from orion.firm.intraday import IntradayEngine
from orion.firm.ledger import MemoryLedger
from orion.firm.market import ReplayMarket
from orion.firm.option_chain import build_table, gather, rule_pick
from orion.firm.review import Reviewer
from orion.llm.gateway import FakeAdapter, Gateway
from orion.paper.charges import round_trip

from .helpers import SESSION, at, snapshot
from .test_options import option_bars, scaled
from .test_quant import orb_session

OPT_EXP = date(2026, 12, 16)
FUT_EXP = date(2026, 12, 18)
MCX = default_desks()["mcx-options"]


def leg(symbol, ltp=120.0, spread=0.4, delta=0.5, theta=-3.0, volume=5000, oi=1000):
    return {"symbol": symbol, "ltp": ltp, "bid": ltp - spread / 2, "ask": ltp + spread / 2, "volume": volume,
            "oi": oi, "lotsize": 1, "implied_volatility": 30.0, "delta": delta, "gamma": 0.001, "theta": theta,
            "vega": 5.0}


def chain(root, atm=5000.0, step=50.0, over=None):
    over = over or {}
    rows = []
    for i in range(-4, 5):
        k = atm + i * step
        exp = OPT_EXP.strftime("%d%b%y").upper()
        ce_delta = max(0.05, min(0.95, 0.5 - i * 0.12))
        rows.append({"strike": k,
                     "ce": leg(f"{root}{exp}{int(k)}CE", ltp=max(5.0, 120 - i * 40), delta=ce_delta,
                               **over.get(int(k), {})),
                     "pe": leg(f"{root}{exp}{int(k)}PE", ltp=max(5.0, 120 + i * 40), delta=-(1 - ce_delta))})
    return {"underlying_ltp": atm, "atm_strike": atm, "chain": rows}


class FakeChains:
    def __init__(self, payloads: dict[str, dict]):
        self.payloads = payloads
        self.calls = 0

    def expiries(self, root, today):
        return [OPT_EXP] if root in self.payloads else []

    def chain(self, root, expiry, strikes_each_side):
        self.calls += 1
        return self.payloads[root]


class FakeExpiries:
    def expiries(self, underlying, exchange, today):
        return [FUT_EXP]


def table(desk=MCX, chains=None, capital=300_000, side="BUY"):
    chains = chains or [("CRUDEOIL", OPT_EXP, chain("CRUDEOIL")), ("CRUDEOILM", OPT_EXP, chain("CRUDEOILM"))]
    return build_table(chains=chains, multipliers={"CRUDEOIL": 100, "CRUDEOILM": 10}, side=side, entry=5000,
                       stop=4960, target=5060, desk=desk, risk=RiskConfig(), capital=capital, today=SESSION)


# ------------------------------------------------------------ chain table ---


def test_table_metrics_moneyness_and_minis():
    rows = table()
    atm = next(r for r in rows if r.root == "CRUDEOIL" and r.moneyness == "ATM")
    assert atm.option_type == "CE" and atm.multiplier == 100 and atm.premium_per_lot == pytest.approx(120.2 * 100)
    assert atm.theta_pct_day == 2.5 and atm.spread_pct == pytest.approx(0.33, abs=0.01)
    # gain = 0.5*60 + 0.5*0.001*60^2 = 31.8; decay = 3*0.5 = 1.5; risk = min(0.5*40, 120.2*0.4) + 1.5 = 21.5
    assert atm.expected_premium_at_target == pytest.approx(120 + 31.8 - 1.5)
    assert atm.premium_reward_risk == pytest.approx((31.8 - 1.5) / 21.5, abs=0.01)
    labels = {r.moneyness for r in rows if r.root == "CRUDEOIL"}
    assert labels == {"ITM2", "ITM1", "ATM", "OTM1", "OTM2", "OTM3"}  # ITM2..OTM3 only
    mini = next(r for r in rows if r.root == "CRUDEOILM" and r.moneyness == "ATM")
    assert mini.mini and mini.multiplier == 10 and mini.exchange == "MCX"
    puts = table(side="SELL")
    assert {r.option_type for r in puts} == {"PE"}
    itm_put = next(r for r in puts if r.root == "CRUDEOIL" and r.moneyness == "ITM1")
    assert itm_put.strike == 5050  # puts are in the money above the futures price


def test_hard_filters_keep_their_reasons():
    wide = chain("CRUDEOIL", over={5000: {"spread": 5.0}, 5050: {"theta": -20.0}, 5100: {"volume": 3}})
    rows = table(chains=[("CRUDEOIL", OPT_EXP, wide)], capital=100_000)  # cap 10% = ₹10,000 per position
    by = {r.moneyness: r for r in rows}
    assert not by["ATM"].eligible and "spread" in by["ATM"].reason
    assert not by["OTM1"].eligible and "decays" in by["OTM1"].reason
    assert not by["OTM2"].eligible and "volume" in by["OTM2"].reason
    assert not by["ITM1"].eligible and "premium cap" in by["ITM1"].reason  # 160 x 100 = ₹16,000 per lot


def test_rule_prefers_the_mini_and_skips_when_nothing_qualifies():
    rows = table()
    assert rule_pick(rows, prefer_mini=True).root == "CRUDEOILM"
    assert rule_pick(rows, prefer_mini=False) is not None
    dead = chain("CRUDEOIL", over={k: {"volume": 0} for k in range(4800, 5201, 50)})
    assert rule_pick(table(chains=[("CRUDEOIL", OPT_EXP, dead)]), prefer_mini=True) is None


def test_gather_offers_the_mini_only_on_mcx_and_when_enabled():
    src = FakeChains({"CRUDEOIL": chain("CRUDEOIL"), "CRUDEOILM": chain("CRUDEOILM")})
    assert [r for r, *_ in gather(src, MCX, "CRUDEOIL", SESSION)] == ["CRUDEOIL", "CRUDEOILM"]
    no_minis = MCX.model_copy(update={"option_include_minis": False})
    assert [r for r, *_ in gather(src, no_minis, "CRUDEOIL", SESSION)] == ["CRUDEOIL"]


# ---------------------------------------------------------------- engine ---


def desk_for_test(**update):
    return MCX.model_copy(update={"watchlist": ["CRUDEOIL"], "setups": ["orb"], "timeframe": "5m",
                                  "session_open": None, "session_close": None, "last_entry_time": None,
                                  "square_off_time": None, "stop_atr": None, "target_r": None,
                                  "breakeven_at_r": None, **update})


def strategist_says(answer):
    def respond(model, system, user):
        if "options strategist" in system:
            return answer(user) if callable(answer) else answer
        return {"action": "approve", "size_multiplier": 1.0, "confidence": 0.7, "reasons": ["fine"], "risks": []}
    return respond


def run_mcx(respond=None, chains=None, desk_update=None, scans_until=(10, 30)):
    snap = snapshot(desk=desk_for_test(**(desk_update or {})),
                    scoring={"score_threshold": 50, "strict_threshold": 50, "cio_grey_zone": 0})
    fut = f"CRUDEOIL{FUT_EXP.strftime('%d%b%y').upper()}FUT"
    exp = OPT_EXP.strftime("%d%b%y").upper()
    bars = {(fut, "5m"): scaled(orb_session())}
    for root in ("CRUDEOIL", "CRUDEOILM"):
        for i, k in enumerate(range(4800, 5201, 50)):
            bars[(f"{root}{exp}{k}CE", "5m")] = option_bars(max(5.0, 120 - (i - 4) * 40), jump_at=None, jump=0)
    market = ReplayMarket(bars, "5m")
    ledger = MemoryLedger(mode="replay")
    adapter = FakeAdapter(respond) if respond else None
    reviewer = Reviewer(Gateway({"anthropic": adapter}), ledger) if adapter else None
    src = chains or FakeChains({"CRUDEOIL": chain("CRUDEOIL"), "CRUDEOILM": chain("CRUDEOILM")})
    engine = IntradayEngine(ledger, market, reviewer, FakeExpiries(), None, chains=src)
    t = at(9, 20)
    while t <= at(*scans_until):
        engine.monitor(snap, t)
        engine.scan(snap, "test-desk", t)
        t += timedelta(minutes=5)
    return ledger, adapter, src


def test_strategist_choice_is_bought_one_lot_with_the_spec_multiplier():
    exp = OPT_EXP.strftime("%d%b%y").upper()
    pick = {"action": "buy", "symbol": f"CRUDEOILM{exp}5000CE", "confidence": 0.7,
            "reasons": ["ATM mini: delta 0.5, decays 2.5%/day"]}
    ledger, adapter, src = run_mcx(strategist_says(pick))
    filled = [d for d in ledger.decisions.values() if d["status"] == "filled"]
    assert len(filled) == 1 and len(ledger.decisions) == 1  # later bars: already acted on this signal today
    d = filled[0]
    assert d["symbol"] == pick["symbol"] and d["final_qty"] == 1 and d["multiplier"] == 10
    assert d["underlying"] == "CRUDEOIL" and d["features"]["chain"]["mini"] is True
    steps = d["review"]["steps"]
    assert steps[0]["purpose"] == "strike_selection" and steps[0]["outcome"] == "approve"
    assert steps[1]["purpose"] == "review"
    strategist_runs = [r for r in ledger.agent_runs.values() if r.purpose == "strike_selection"]
    assert len(strategist_runs) == 1 and strategist_runs[0].decision_id == d["id"]
    assert "chain_metrics" in next(c["user"] for c in adapter.calls if "options strategist" not in c["system"])
    p = next(iter(ledger.positions.values()))
    assert p.multiplier == 10 and p.exchange == "MCX" and p.qty == 1


def test_strategist_skip_is_a_vetoed_decision_and_not_asked_again():
    skip = {"action": "skip", "symbol": "", "confidence": 0.8, "reasons": ["IV 30 prices in more than the move"]}
    ledger, adapter, _ = run_mcx(strategist_says(skip))
    (d,) = ledger.decisions.values()
    assert d["status"] == "vetoed" and d["symbol"].endswith("FUT") and d["instrument"] == "options"
    assert d["review"]["steps"][0]["note"] == "IV 30 prices in more than the move"
    assert not ledger.positions
    assert sum("options strategist" in c["system"] for c in adapter.calls) == 1


def test_unusable_answer_falls_back_to_the_rule():
    bogus = {"action": "buy", "symbol": "NOT-IN-THE-TABLE", "confidence": 0.5, "reasons": ["x"]}
    ledger, _, _ = run_mcx(strategist_says(bogus))
    d = next(iter(ledger.decisions.values()))
    steps = d["review"]["steps"]
    assert steps[0]["outcome"] == "error" and steps[1]["outcome"] == "deterministic"
    assert "unusable" in steps[1]["note"] and d["symbol"].startswith("CRUDEOILM")  # rule prefers the mini


def test_without_agents_the_rule_picks_and_nothing_eligible_skips():
    ledger, _, _ = run_mcx(None)
    d = next(iter(ledger.decisions.values()))
    assert d["review"]["steps"][0]["note"].startswith("Rule pick (the strategist is unavailable)")
    dead = FakeChains({"CRUDEOIL": chain("CRUDEOIL", over={k: {"volume": 0} for k in range(4800, 5201, 50)})})
    ledger, _, _ = run_mcx(None, chains=dead, desk_update={"option_include_minis": False})
    (d,) = ledger.decisions.values()
    assert d["status"] == "vetoed" and d["review"]["steps"][0]["note"].startswith("No option worth buying")


def test_resolve_mcx_options_scans_the_front_future():
    snap = snapshot(desk=MCX)
    t = resolve(snap, MCX, "CRUDEOIL", at(17, 15), FakeExpiries())
    assert t.symbol == "CRUDEOIL18DEC26FUT" and t.instrument == "options" and t.exchange == "MCX"
    assert t.underlying == "CRUDEOIL" and t.multiplier == 100


def test_mcx_option_charges_use_ctt_not_stt():
    cfg = PaperBrokerConfig()
    mcx = round_trip(cfg, side="BUY", qty=1, entry=300, exit=330, multiplier=10, instrument="options", exchange="MCX")
    nse = round_trip(cfg, side="BUY", qty=1, entry=300, exit=330, multiplier=10, instrument="options")
    assert mcx.stt == pytest.approx(3300 * 0.05 / 100, abs=0.01)
    assert mcx.exchange == pytest.approx(6300 * 0.0418 / 100, abs=0.01)
    assert nse.stt == pytest.approx(3300 * 0.1 / 100, abs=0.01)


def test_defaults_add_the_desk_and_the_strategist():
    assert default_agents()["options-strategist"].role == "options_strategist"
    d = default_desks()["mcx-options"]
    assert d.instrument == "options" and d.exchange == "MCX" and d.option_lots == 1 and d.option_include_minis


@pytest.mark.db
def test_seed_creates_new_entities_without_touching_existing(clean_engine):
    from orion.api.app import BOARD
    from orion.config.store import ConfigStore, seed_defaults

    store = ConfigStore(clean_engine)
    seed_defaults(store)
    doc = store.get("desk", "index-options")
    store.save("desk", "index-options", {**doc.data, "capital_inr": 123_000.0}, base_version=doc.version,
               author=BOARD)
    assert store.get("desk", "mcx-options").data["exchange"] == "MCX"
    assert store.get("agent", "options-strategist").data["role"] == "options_strategist"
    seed_defaults(store)
    assert store.get("desk", "index-options").data["capital_inr"] == 123_000.0


@pytest.mark.db
def test_recorder_snapshots_mcx_chains(clean_engine):
    from sqlalchemy import text

    from orion.config.schema import RecorderConfig
    from orion.data.recorder import Recorder

    class Client:
        def __init__(self):
            self.calls = []

        def call(self, endpoint, payload):
            self.calls.append((endpoint, payload))
            if endpoint == "expiry":
                return ["16-DEC-26"]
            return chain(payload["underlying"])

    with clean_engine.begin() as c:
        c.execute(text("truncate chain_snapshots, recorder_runs"))
    client = Client()
    cfg = RecorderConfig(mcx_option_underlyings=["CRUDEOIL", "CRUDEOILM"], mcx_strikes_each_side=5,
                         request_spacing_s=0.05)
    res = Recorder(client, clean_engine, cfg).snapshot_chains(mcx=True)
    assert res.snapshots == 2 and not res.errors
    chains = [p for e, p in client.calls if e == "optionchain"]
    assert {p["underlying"] for p in chains} == {"CRUDEOIL", "CRUDEOILM"}
    assert all(p["exchange"] == "MCX" and p["strike_count"] == 5 for p in chains)
    with clean_engine.connect() as c:
        assert c.execute(text("select count(*) from chain_snapshots where exchange = 'MCX'")).scalar_one() == 2
