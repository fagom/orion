"""Chain-level context: OI walls ahead/behind in R, target beyond the wall, PCR, max pain, skew, PCR/OI change
today and IV rank from recorded snapshots; and that options decisions carry it to the strategist and analyst."""

from datetime import date, datetime

from orion.data.candles import IST
from orion.firm.chain_context import chain_context, max_pain, _rows
from orion.firm.option_chain import context_for

TODAY = date(2026, 12, 2)
EXP = date(2026, 12, 8)


def payload(ce_oi: dict[int, float], pe_oi: dict[int, float], atm=25600, iv=15.0, put_skew=2.0):
    strikes = sorted(set(ce_oi) | set(pe_oi))
    return {"underlying_ltp": atm + 5, "atm_strike": atm, "chain": [
        {"strike": k,
         "ce": {"oi": ce_oi.get(k, 100), "implied_volatility": iv},
         "pe": {"oi": pe_oi.get(k, 100), "implied_volatility": iv + (put_skew if k < atm else 0)}}
        for k in strikes]}


STRIKES = range(25400, 25801, 50)
CALLS = {k: 100 for k in STRIKES} | {25700: 5000, 25800: 3500}   # resistance at 25700
PUTS = {k: 100 for k in STRIKES} | {25500: 6000, 25450: 1000}    # support at 25500


def test_long_sees_the_call_wall_ahead_and_put_support_behind():
    c = chain_context(payload(CALLS, PUTS), side="BUY", entry=25600, stop=25550, target=25750, expiry=EXP,
                      today=TODAY)
    assert c["available"] and c["call_wall"] == 25700 and c["put_wall"] == 25500
    assert c["wall_ahead"] == 25700 and c["wall_ahead_r"] == 2.0          # (25700-25600)/50
    assert c["wall_behind"] == 25500 and c["wall_behind_r"] == 2.0
    assert c["target_r"] == 3.0 and c["target_beyond_wall"] is True
    assert c["pcr_oi"] == round(sum(PUTS.values()) / sum(CALLS.values()), 2)
    assert c["iv_skew_put_minus_call"] == 2.0 and c["atm_iv"] == 15.0
    assert any("25700" in n and "beyond" in n for n in c["notes"])


def test_short_mirrors_walls():
    c = chain_context(payload(CALLS, PUTS), side="SELL", entry=25600, stop=25650, target=25520, expiry=EXP,
                      today=TODAY)
    assert c["wall_ahead"] == 25500 and c["wall_behind"] == 25700
    assert c["target_beyond_wall"] is False                                # 25520 stops short of 25500


def test_max_pain_sits_between_the_walls():
    assert max_pain(_rows(payload(CALLS, PUTS))) in (25500, 25550, 25600, 25650, 25700)
    assert max_pain(_rows(payload({25500: 1, 25600: 1}, {25500: 1000, 25600: 1}))) == 25500


def test_history_gives_pcr_and_oi_change_today_and_iv_rank():
    first = payload(CALLS, PUTS, iv=12.0)
    hist = [{"taken_at": datetime(2026, 11, 24 + i % 6, 10, 0, tzinfo=IST), "atm_strike": 25600,
             "chain": payload(CALLS, PUTS, iv=10.0 + i * 0.2)["chain"]} for i in range(25)]
    hist.append({"taken_at": datetime(2026, 12, 2, 9, 30, tzinfo=IST), "atm_strike": 25600, "chain": first["chain"]})
    now_puts = PUTS | {25600: 2100}
    c = chain_context(payload(CALLS, now_puts, iv=14.0), side="BUY", entry=25600, stop=25550, target=25650,
                      expiry=EXP, today=TODAY, history=hist)
    assert c["atm_pe_oi_change_today"] == 2000 and c["atm_ce_oi_change_today"] == 0
    assert c["pcr_change_today"] > 0
    assert c["iv_rank_10d"] == 85  # 22 of the 26 recorded ATM IVs are at or below 14.0


def test_two_days_of_snapshots_are_not_enough_for_an_iv_rank():
    hist = [{"taken_at": datetime(2026, 12, 1 + i % 2, 10, i, tzinfo=IST), "atm_strike": 25600,
             "chain": payload(CALLS, PUTS, iv=10.0 + i * 0.1)["chain"]} for i in range(30)]
    c = chain_context(payload(CALLS, PUTS), side="BUY", entry=25600, stop=25550, target=25650, expiry=EXP,
                      today=TODAY, history=hist)
    assert c["iv_rank_10d"] is None and c["pcr_change_today"] is not None


def test_too_little_history_gives_no_iv_rank_and_empty_chain_is_unavailable():
    c = chain_context(payload(CALLS, PUTS), side="BUY", entry=25600, stop=25550, target=25650, expiry=EXP,
                      today=TODAY, history=[])
    assert c["iv_rank_10d"] is None and c["pcr_change_today"] is None
    assert chain_context({"chain": []}, side="BUY", entry=1, stop=0, target=2, expiry=EXP,
                         today=TODAY) == {"available": False, "reason": "empty chain"}


def test_context_for_reads_the_nearest_expiry_and_never_raises():
    class Src:
        def expiries(self, root, today):
            return [date(2026, 12, 29), EXP, date(2026, 11, 25)]

        def chain(self, root, expiry, strikes):
            assert expiry == EXP and strikes == 15
            return payload(CALLS, PUTS)

    now = datetime(2026, 12, 2, 10, 0, tzinfo=IST)
    c = context_for(Src(), "nifty", side="BUY", entry=25600, stop=25550, target=25650, now=now)
    assert c["available"] and c["expiry"] == "2026-12-08"

    class Broken(Src):
        def chain(self, root, expiry, strikes):
            raise RuntimeError("broker down")

    assert context_for(Broken(), "NIFTY", side="BUY", entry=1, stop=0, target=2, now=now) == {
        "available": False, "reason": "broker down"}


def test_options_decision_carries_the_context_to_the_strategist_and_analyst():
    from .test_option_strategist import OPT_EXP, run_mcx, strategist_says

    exp = OPT_EXP.strftime("%d%b%y").upper()
    seen = {}

    def answer(user):
        seen["strategist"] = user
        return {"action": "buy", "symbol": f"CRUDEOILM{exp}5000CE", "confidence": 0.7, "reasons": ["ok"]}

    ledger, adapter, _ = run_mcx(strategist_says(answer))
    d = next(iter(ledger.decisions.values()))
    ctx = d["features"]["chain_context"]
    assert ctx["available"] and ctx["expiry"] == OPT_EXP.isoformat() and "wall_ahead" in ctx
    assert "chain_context" in seen["strategist"] and "wall_ahead_r" in seen["strategist"]
    analyst = next(c["user"] for c in adapter.calls if "options strategist" not in c["system"])
    assert "chain_context" in analyst


def test_study_groups_trades_by_context_and_halves():
    from orion.backtest.chain_study import Trade, report

    def t(day, net, **ctx):
        return Trade(date(2026, 12, day), "index-options", "BUY", net, {"available": True, **ctx})

    out = report([t(2, 500, target_beyond_wall=False, wall_ahead_r=2.5, pcr_change_today=0.2),
                  t(3, -300, target_beyond_wall=True, wall_ahead_r=0.6, pcr_change_today=-0.3),
                  t(9, 400, target_beyond_wall=False, wall_ahead_r=1.5, iv_rank_10d=20)])
    assert "3 trades" in out and "target beyond the wall ahead" in out
    assert "with the trade" in out and "against the trade" in out and "<1R" in out and "low (<33)" in out
    assert "No closed options trades" in report([])
