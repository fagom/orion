"""Index trend desk: the rule, the nightly evaluation, next-session fills, rolls and exits on a fake market."""

from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import text

from orion.config.schema import PaperBrokerConfig, TrendConfig
from orion.data.candles import IST
from orion.trend.desk import Market, TrendDesk
from orion.trend.signals import backtest_trades, ema, evaluate


def sessions(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def down_then_up(n_down=80, n_up=1):
    """A slow fall then rising closes: the fast average crosses above the slow one after the turn."""
    xs = [20000 - 20 * i for i in range(n_down)]
    for i in range(n_up):
        xs.append(xs[-1] + 150)
    return xs


class FakeMarket:
    def __init__(self, days, closes, spot=20000.0, lot=65):
        self.days, self.closes, self.spot, self.lot = list(days), list(closes), spot, lot
        self.quotes: dict[str, dict] = {}
        self.expiry_list: list[date] = []
        self.premium = 500.0

    def market(self) -> Market:
        return Market(self._closes, lambda root, today: self.expiry_list, self._chain, self.quotes.get)

    def _closes(self, sym, start, end):
        return [(d, c) for d, c in zip(self.days, self.closes) if start <= d <= end]

    def _chain(self, root, expiry, n):
        rows = []
        for k in range(int(self.spot) - 1500, int(self.spot) + 500, 100):
            intrinsic = max(self.spot - k, 0)
            ask = intrinsic + self.premium
            rows.append({"strike": float(k), "ce": {"symbol": f"{root}{expiry:%d%b%y}{k}CE".upper(), "bid": ask * 0.99,
                                                    "ask": ask, "ltp": ask * 0.995, "lotsize": self.lot}})
        return {"underlying_ltp": self.spot, "chain": rows}


def cfg(**kw) -> TrendConfig:
    return TrendConfig(**kw)


def at(d: date, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime.combine(d, time(h, m), IST)


# ------------------------------------------------------------ the rule
def test_ema_matches_pandas_adjusted_weighting():
    xs = [1.0, 2.0, 3.0, 4.0]
    w = 1 - 2 / 3   # span 2
    want = (4 + 3 * w + 2 * w**2 + 1 * w**3) / (1 + w + w**2 + w**3)
    assert ema(xs, 2)[-1] == pytest.approx(want)


def test_cross_up_then_trailing_stop_exit():
    xs = down_then_up(80, 0)
    days = sessions(date(2025, 1, 1), 200)
    # rise until the cross, keep rising, then a sharp fall
    while True:
        xs.append(xs[-1] + 150)
        st = evaluate("NIFTY", days[: len(xs)], xs, fast=10, slow=50, atr_sessions=14, trail_atr=3)
        if st.crossed_up:
            break
    sig = days[len(xs) - 1]
    for _ in range(10):
        xs.append(xs[-1] + 150)
    st = evaluate("NIFTY", days[: len(xs)], xs, fast=10, slow=50, atr_sessions=14, trail_atr=3, in_trade_since=sig)
    assert not st.exit and st.best == xs[-1]
    xs.append(xs[-1] * 0.95)
    st = evaluate("NIFTY", days[: len(xs)], xs, fast=10, slow=50, atr_sessions=14, trail_atr=3, in_trade_since=sig)
    assert st.exit and "trailing stop" in st.exit_reason
    trades = backtest_trades(days[: len(xs)], xs, fast=10, slow=50, atr_sessions=14, trail_atr=3)
    assert trades == [(sig, days[len(xs) - 1])]


def test_no_exit_on_signal_day_and_needs_history():
    with pytest.raises(ValueError):
        evaluate("NIFTY", sessions(date(2025, 1, 1), 30), [1.0] * 30, fast=10, slow=50, atr_sessions=14, trail_atr=3)


# ------------------------------------------------------------ the desk
def setup_cross(fm: FakeMarket) -> date:
    """Extend fm's closes until a cross; return that day."""
    while True:
        fm.closes.append(fm.closes[-1] + 150)
        st = evaluate("NIFTY", fm.days[: len(fm.closes)], fm.closes, fast=10, slow=50, atr_sessions=14, trail_atr=3)
        if st.crossed_up:
            return fm.days[len(fm.closes) - 1]


def test_evaluate_waits_for_the_close_then_signals_once(clean_engine):
    days = sessions(date(2025, 1, 1), 300)
    fm = FakeMarket(days, down_then_up(80, 0))
    d = setup_cross(fm)
    desk = TrendDesk(clean_engine, fm.market())
    c = cfg(symbols=["NIFTY"])
    nxt = days[days.index(d) + 1]
    assert desk.evaluate(c, nxt).status == "no_data"            # tomorrow's close is not out
    res = desk.evaluate(c, d)
    assert res.status == "succeeded" and res.signals == 1
    assert desk.evaluate(c, d).note == "already evaluated"
    with clean_engine.connect() as cn:
        s = cn.execute(text("select action, status from trd_signals")).one()
        run = cn.execute(text("select states from trd_runs where status = 'succeeded'")).scalar_one()
    assert tuple(s) == ("enter", "pending") and run["NIFTY"]["crossed_up"] is True


def test_entry_picks_deepest_itm_call_that_fits_the_stake(clean_engine):
    days = sessions(date(2025, 1, 1), 300)
    fm = FakeMarket(days, down_then_up(80, 0))
    d = setup_cross(fm)
    today = days[days.index(d) + 1]
    fm.expiry_list = [today + timedelta(days=20), today + timedelta(days=40), today + timedelta(days=62)]
    desk = TrendDesk(clean_engine, fm.market())
    c = cfg(symbols=["NIFTY"], capital_inr=400_000, stake_pct=25)   # ₹1L stake
    desk.evaluate(c, d)
    assert desk.act(c, PaperBrokerConfig(), at(today, "15:15"))["entries"] == 1
    with clean_engine.connect() as cn:
        p = cn.execute(text("select * from trd_positions")).mappings().one()
        s = cn.execute(text("select status, status_reason from trd_signals")).one()
    # ₹1L / 65 = ₹1,538 a unit -> intrinsic up to 1,038 -> strike 19,000 (5% ITM floor), cost 1,500 x 65 = 97,500
    assert p["expiry"] == today + timedelta(days=62) and float(p["strike"]) == 19000 and p["lots"] == 1
    assert p["signal_date"] == d and s[0] == "filled"
    # a second call the same day does nothing
    assert desk.act(c, PaperBrokerConfig(), at(today, "15:16")) == {"exits": 0, "rolls": 0, "entries": 0}


def test_entry_skipped_when_even_atm_does_not_fit(clean_engine):
    days = sessions(date(2025, 1, 1), 300)
    fm = FakeMarket(days, down_then_up(80, 0))
    d = setup_cross(fm)
    today = days[days.index(d) + 1]
    fm.expiry_list = [today + timedelta(days=60)]
    fm.premium = 2000      # ATM lot = 2,000 x 65 = 1.3L
    desk = TrendDesk(clean_engine, fm.market())
    c = cfg(symbols=["NIFTY"], capital_inr=100_000, stake_pct=25)
    desk.evaluate(c, d)
    desk.act(c, PaperBrokerConfig(), at(today, "15:15"))
    with clean_engine.connect() as cn:
        st, why = cn.execute(text("select status, status_reason from trd_signals")).one()
        assert cn.execute(text("select count(*) from trd_positions")).scalar_one() == 0
    assert st == "skipped" and "above the ₹25,000 stake" in why


def test_roll_then_trend_exit(clean_engine):
    days = sessions(date(2025, 1, 1), 300)
    fm = FakeMarket(days, down_then_up(80, 0))
    d = setup_cross(fm)
    i = days.index(d)
    today = days[i + 1]
    fm.expiry_list = [today + timedelta(days=35)]
    desk = TrendDesk(clean_engine, fm.market())
    c = cfg(symbols=["NIFTY"])
    paper = PaperBrokerConfig()
    desk.evaluate(c, d)
    desk.act(c, paper, at(today, "15:15"))
    leg = desk._open_legs("NIFTY")[0]

    # 25 days later fewer than 15 days remain: roll to the next expiry under the same trade
    later = today + timedelta(days=25)
    while later.weekday() >= 5:
        later += timedelta(days=1)
    fm.expiry_list = [today + timedelta(days=35), later + timedelta(days=58)]
    fm.quotes[leg["option_symbol"]] = {"bid": 1800.0, "ltp": 1810.0}
    assert desk.act(c, paper, at(later, "15:15"))["rolls"] == 1
    legs = desk._open_legs("NIFTY")
    assert len(legs) == 1 and legs[0]["trade_id"] == leg["trade_id"] and legs[0]["expiry"] == later + timedelta(days=58)

    # the trend breaks at a close -> exit signal -> sold next session at the bid
    j = days.index(later)
    fm.closes = fm.closes[: i + 1] + [fm.closes[i] + 150 * k for k in range(1, j - i)] + [fm.closes[i] * 0.8]
    ev_day = days[len(fm.closes) - 1]
    assert desk.evaluate(c, ev_day).signals == 1
    nxt = days[days.index(ev_day) + 1]
    fm.quotes[legs[0]["option_symbol"]] = {"bid": 900.0, "ltp": 905.0}
    assert desk.act(c, paper, at(nxt, "15:15"))["exits"] == 1
    b = desk.book(c)
    assert not b["open"] and b["trades"] == 1 and len(b["closed"]) == 2
    assert {p["exit_reason"] for p in b["closed"]} == {"roll", "trend"}
    assert b["realised"] == pytest.approx(sum(float(p["net_pnl"]) for p in b["closed"]))


def test_stale_signal_expires(clean_engine):
    days = sessions(date(2025, 1, 1), 300)
    fm = FakeMarket(days, down_then_up(80, 0))
    d = setup_cross(fm)
    desk = TrendDesk(clean_engine, fm.market())
    c = cfg(symbols=["NIFTY"])
    desk.evaluate(c, d)
    two_later = days[days.index(d) + 2]
    desk.act(c, PaperBrokerConfig(), at(two_later, "15:15"))
    with clean_engine.connect() as cn:
        assert cn.execute(text("select status from trd_signals")).scalar_one() == "expired"
