"""The account guard: the firm's daily hard stop.

Every few seconds it reads the real broker account through OpenAlgo
(read-only: available cash, margin used, collateral and the day's realised +
unrealised M2M) and Orion's own paper P&L across all desks, records a
snapshot, and halts trading for the rest of the day when:

* the broker day P&L reaches the loss limit (catches losses from trading done
  outside Orion on the same account), or
* the paper day P&L across desks reaches the paper loss limit, or
* available cash falls below the configured floor.

Real money and paper money are judged on their own scales: the account limit is
the smaller of a ₹ amount and a % of the real balance; the paper limit is a % of
the paper desks' total capital.
A halt blocks every new entry at the risk gate and, if configured, closes
open paper positions. It applies to one session date and resets the next day;
the board can resume early from the dashboard. Deterministic: no LLM decides
whether to stop.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine, text

from orion.config.schema import AccountGuardConfig
from orion.data.openalgo_client import UNAVAILABLE, as_float


@dataclass
class GuardReading:
    available_cash: float | None
    collateral: float | None
    utilised: float | None
    broker_day_pnl: float | None
    paper_day_pnl: float
    broker_error: str | None = None

    @property
    def balance(self) -> float | None:
        parts = [self.available_cash, self.utilised, self.collateral]
        return sum(p for p in parts if p is not None) if self.available_cash is not None else None


@dataclass
class GuardResult:
    reading: GuardReading
    limit_inr: float      # real-account limit
    halted: bool          # halted by this check
    already_halted: bool
    reason: str | None = None
    source: str | None = None
    flattened: int = 0


def loss_limit(cfg: AccountGuardConfig, balance: float | None) -> float:
    """Real-account limit: the smaller of the ₹ amount and the % of balance (when both apply)."""
    limits = [cfg.broker_loss_limit_inr] if cfg.broker_loss_limit_inr > 0 else []
    if cfg.broker_loss_limit_pct_of_balance > 0 and balance:
        limits.append(balance * cfg.broker_loss_limit_pct_of_balance / 100)
    return min(limits) if limits else float("inf")


def paper_limit(cfg: AccountGuardConfig, paper_capital: float) -> float:
    """Paper-book limit: % of the paper desks' total capital (paper money, judged on its own scale)."""
    if cfg.paper_loss_limit_pct <= 0 or paper_capital <= 0:
        return float("inf")
    return paper_capital * cfg.paper_loss_limit_pct / 100


def breach(cfg: AccountGuardConfig, r: GuardReading, paper_capital: float) -> tuple[str, str] | None:
    """(source, reason) of the first breached rule, or None."""
    limit = loss_limit(cfg, r.balance)
    if cfg.watch_broker_pnl and r.broker_day_pnl is not None and r.broker_day_pnl <= -limit:
        return "broker_pnl", f"Account day P&L ₹{r.broker_day_pnl:,.0f} reached the account loss limit (₹{-limit:,.0f})"
    plimit = paper_limit(cfg, paper_capital)
    if cfg.watch_paper_pnl and r.paper_day_pnl <= -plimit:
        return "paper_pnl", (f"Orion paper day P&L ₹{r.paper_day_pnl:,.0f} reached the paper loss limit "
                             f"(₹{-plimit:,.0f})")
    if cfg.min_available_cash_inr > 0 and r.available_cash is not None and r.available_cash < cfg.min_available_cash_inr:
        return "cash_floor", (f"Available cash ₹{r.available_cash:,.0f} is below the floor "
                              f"₹{cfg.min_available_cash_inr:,.0f}")
    return None


class AccountGuard:
    def __init__(self, client, ledger, engine: Engine | None = None):
        self.client = client
        self.ledger = ledger
        self.engine = engine  # for snapshots; None in tests/replays

    def read(self, cfg: AccountGuardConfig, now: datetime) -> GuardReading:
        paper = self.ledger.book_state(now.date(), 0.0).day_pnl
        if not cfg.watch_broker_pnl and cfg.min_available_cash_inr <= 0 and cfg.broker_loss_limit_pct_of_balance <= 0:
            return GuardReading(None, None, None, None, paper)
        try:
            f = self.client.call("funds") or {}
        except UNAVAILABLE as e:  # still judge the paper book below
            return GuardReading(None, None, None, None, paper, broker_error=(str(e) or type(e).__name__)[:300])
        realized, unrealized = as_float(f.get("m2mrealized")), as_float(f.get("m2munrealized"))
        day = None if realized is None and unrealized is None else (realized or 0) + (unrealized or 0)
        return GuardReading(as_float(f.get("availablecash")), as_float(f.get("collateral")),
                            as_float(f.get("utiliseddebits")), day, paper)

    def check(self, cfg: AccountGuardConfig, now: datetime, flatten=None, paper_capital: float = 0.0) -> GuardResult:
        """`flatten()` closes open paper positions and returns how many; called on a fresh halt if configured."""
        r = self.read(cfg, now)
        self._snapshot(now, r)
        limit = loss_limit(cfg, r.balance)
        already = self.ledger.day_halt(now.date()) is not None
        if already or not cfg.enabled:
            return GuardResult(r, limit, False, already)
        hit = breach(cfg, r, paper_capital)
        if hit is None:
            return GuardResult(r, limit, False, False)
        source, reason = hit
        if not self.ledger.halt_day(now.date(), source=source, reason=reason):
            return GuardResult(r, limit, False, True)  # halted (or resumed) earlier today: never re-halt a resume
        n = 0
        if cfg.flatten_on_halt and flatten is not None:
            n = len(flatten())
            self.ledger.set_flattened(now.date(), n)
        return GuardResult(r, limit, True, False, reason, source, n)

    def _snapshot(self, now: datetime, r: GuardReading) -> None:
        if self.engine is None:
            return
        with self.engine.begin() as c:
            c.execute(
                text(
                    """
                    insert into account_snapshots (session_date, available_cash, collateral, utilised,
                      broker_day_pnl, paper_day_pnl, broker_error)
                    values (:d, :a, :c, :u, :b, :p, :e)
                    """
                ),
                {"d": now.date(), "a": r.available_cash, "c": r.collateral, "u": r.utilised, "b": r.broker_day_pnl,
                 "p": round(r.paper_day_pnl, 2), "e": r.broker_error},
            )


def account_watch_due(cfg: AccountGuardConfig, now: datetime, is_trading_day) -> bool:
    """Read the real account now? Exchange hours, not Orion's desk hours: the account trades all day."""
    h1, m1 = (int(x) for x in cfg.watch_from.split(":"))
    h2, m2 = (int(x) for x in cfg.watch_until.split(":"))
    t = (now.hour, now.minute)
    return (h1, m1) <= t <= (h2, m2) and (is_trading_day(now.date(), "NSE") or is_trading_day(now.date(), "MCX"))
