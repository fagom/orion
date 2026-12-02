"""The long-term desk: the weekly rebalance and the paper CNC book.

    screen (deterministic) → Equity Research theses → Portfolio Manager targets
      → hard exits (trend broken) → sizing within limits → orders
      → auto-approved below the threshold, otherwise the board approves in the Inbox
      → approved orders fill on paper at the next market open (delivery charges)

Without agents (turned off, no API key, or budget exhausted) the book holds the
top-ranked eligible stocks in equal weight. The run records the config versions
it used, every screen row, every thesis and every order.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

from orion.config.schema import LongTermConfig
from orion.config.snapshot import Snapshot
from orion.data.candles import CandleStore, parse_history
from orion.data.openalgo_client import OpenAlgoError
from orion.data.sectors import sector_of
from orion.firm.review import Reviewer
from orion.longterm.screen import ScreenRow, screen
from orion.longterm.sizing import Holding, Order, Target, equal_weight_targets, orders_for
from orion.paper.charges import one_side

log = logging.getLogger("orion.longterm")

THESIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["conviction", "thesis", "risks", "invalidation"],
    "properties": {
        "conviction": {"type": "integer", "description": "1 (weak) to 5 (strong)."},
        "thesis": {"type": "string", "description": "Three to five sentences."},
        "risks": {"type": "array", "items": {"type": "string"}, "description": "Two to four main risks."},
        "invalidation": {"type": "string", "description": "Concrete evidence that would make you exit."},
    },
}

PM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "positions"],
    "properties": {
        "summary": {"type": "string", "description": "Two or three sentences on this week's changes."},
        "positions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["symbol", "action", "target_weight_pct", "reason"],
                "properties": {
                    "symbol": {"type": "string"},
                    "action": {"type": "string", "enum": ["buy", "add", "hold", "trim", "exit", "skip"]},
                    "target_weight_pct": {"type": "number", "description": "Target % of the book (0 to exit/skip)."},
                    "reason": {"type": "string"},
                },
            },
        },
    },
}


@dataclass
class RunResult:
    run_id: str
    screened: int
    shortlisted: int
    orders: list[Order]
    mode: str
    notes: list[str]
    error: str | None = None


class LongTermDesk:
    def __init__(self, engine: Engine, client, reviewer: Reviewer | None):
        self.engine = engine
        self.client = client
        self.reviewer = reviewer
        self.candles = CandleStore(engine)

    # ---------------------------------------------------------------- book
    def holdings(self) -> dict[str, Holding]:
        with self.engine.connect() as c:
            rows = c.execute(text("select symbol, qty, avg_cost, coalesce(last_price, avg_cost) as px from lt_holdings")).all()
        return {r.symbol: Holding(r.symbol, int(r.qty), float(r.avg_cost), float(r.px)) for r in rows}

    def cash(self, capital: float) -> float:
        with self.engine.connect() as c:
            spent = c.execute(text(
                """
                select coalesce(sum(case when side = 'BUY' then qty * fill_price + charges
                                         else -(qty * fill_price - charges) end), 0)
                from lt_orders where status = 'filled'
                """
            )).scalar_one()
        return round(capital - float(spent), 2)

    # ---------------------------------------------------------------- data
    def daily_bars(self, symbol: str, exchange: str, now: datetime) -> Any:
        start = (now - timedelta(days=430)).date().isoformat()
        end = (now + timedelta(days=1)).date().isoformat()
        bars = parse_history(self.client.history(symbol, exchange, "D", start, end))
        bars = bars[bars.index.date < now.date()] if now.hour < 16 else bars  # only completed sessions
        if not bars.empty:
            self.candles.upsert(symbol, exchange, "D", bars.tail(300))
        return bars

    # ----------------------------------------------------------------- run
    def run(self, snap: Snapshot, cfg: LongTermConfig, now: datetime, trigger: str = "schedule") -> RunResult:
        versions = {k: v for k, v in snap.versions.items() if k.startswith(("longterm/", "paper/", "firm/"))}
        versions |= {f"agent/{k}": snap.versions.get(f"agent/{k}", 0) for k in ("equity-research", "portfolio-manager")}
        with self.engine.begin() as c:
            run_id = str(c.execute(text("insert into lt_runs (trigger, config_versions) values (:t, cast(:v as jsonb)) "
                                        "returning id"), {"t": trigger, "v": json.dumps(versions)}).scalar_one())
        try:
            res = self._run(run_id, snap, cfg, now)
            with self.engine.begin() as c:
                c.execute(text("update lt_runs set finished_at = now(), status = 'succeeded', screened = :s, "
                               "shortlisted = :l, orders = :o, mode = :m where id = :id"),
                          {"s": res.screened, "l": res.shortlisted, "o": len(res.orders), "m": res.mode, "id": run_id})
            return res
        except Exception as e:
            log.exception("Long-term run failed")
            with self.engine.begin() as c:
                c.execute(text("update lt_runs set finished_at = now(), status = 'failed', error = :e where id = :id"),
                          {"e": f"{type(e).__name__}: {e}"[:2000], "id": run_id})
            return RunResult(run_id, 0, 0, [], "failed", [], str(e))

    def _run(self, run_id: str, snap: Snapshot, cfg: LongTermConfig, now: datetime) -> RunResult:
        notes: list[str] = []
        holdings = self.holdings()
        bench = self.daily_bars(cfg.benchmark, "NSE_INDEX", now)
        bars: dict[str, Any] = {}
        for sym in dict.fromkeys([*cfg.universe, *holdings]):
            try:
                bars[sym] = self.daily_bars(sym, "NSE", now)
            except OpenAlgoError as e:
                notes.append(f"{sym}: no history ({str(e)[:80]})")
        rows = screen(bars, bench)
        by_symbol = {r.symbol: r for r in rows}
        ranked = [r.symbol for r in rows if r.rank is not None]
        shortlist = [s for s in ranked if s not in holdings][: cfg.shortlist_size]
        failing = {s for s in holdings if not by_symbol.get(s, ScreenRow(s, False)).metrics.get("above_200dma", False)}
        self._save_screen(run_id, rows, set(shortlist))

        mode = "deterministic"
        targets: list[Target] | None = None
        summary = None
        if cfg.use_agents and self.reviewer is not None:
            theses = self._theses(run_id, snap, shortlist, by_symbol, cfg)
            targets, summary = self._pm(run_id, snap, cfg, holdings, shortlist, by_symbol, theses, failing)
            if targets is not None:
                mode = "agents"
        if targets is None:
            targets = equal_weight_targets(cfg, ranked, holdings, failing)
            summary = summary or "Equal weight across the top-ranked eligible stocks (agents not used)."

        if cfg.exit_below_200dma:  # a broken trend overrides any proposal
            for i, t in enumerate(targets):
                if t.symbol in failing and t.weight_pct > 0:
                    targets[i] = Target(t.symbol, 0.0, "exit", "closed below its 200-day average")
                    notes.append(f"{t.symbol}: forced exit, trend broken")

        capital = snap.firm.longterm_capital_inr
        prices = {s: r.metrics["close"] for s, r in by_symbol.items() if "close" in r.metrics}
        orders, size_notes = orders_for(cfg, holdings, self.cash(capital), prices, targets)
        notes += size_notes
        self._save_orders(run_id, orders, cfg)
        # A deterministic line computed from the actual orders, so the record never relies on the agent's arithmetic.
        cash_now = self.cash(capital)
        book_value = cash_now + sum(h.value for h in holdings.values())
        after_cash = cash_now + sum(o.notional for o in orders if o.side == "SELL") - sum(
            o.notional for o in orders if o.side == "BUY")
        plan = (f"Planned: {sum(o.side == 'BUY' for o in orders)} buys, {sum(o.side == 'SELL' for o in orders)} sells; "
                f"about {100 - after_cash / book_value * 100:.0f}% invested and {after_cash / book_value * 100:.0f}% "
                f"in cash once filled." if book_value else "")
        text_out = "\n\n".join(x for x in [summary or "", plan, ("Risk check: " + "; ".join(notes)) if notes else ""] if x)
        with self.engine.begin() as c:
            c.execute(text("update lt_runs set pm_summary = :s where id = :id"), {"s": text_out, "id": run_id})
        return RunResult(run_id, len(rows), len(shortlist), orders, mode, notes)

    # --------------------------------------------------------------- agents
    def _theses(self, run_id, snap, shortlist, by_symbol, cfg) -> dict[str, dict]:
        key = "equity-research"
        agent = snap.agents.get(key)
        out: dict[str, dict] = {}
        if agent is None or not agent.enabled or self.reviewer._budget_exhausted(snap, key, datetime.now().astimezone()):
            return out
        for sym in shortlist:
            m = by_symbol[sym].metrics
            facts = {"symbol": f"NSE:{sym}", "sector": sector_of(sym), "benchmark": cfg.benchmark, **m,
                     "screen_rank": by_symbol[sym].rank, "screen_score": by_symbol[sym].score}
            run, data = self.reviewer._call(snap, key, agent, None, "research",
                                            "Write the thesis for this shortlisted stock.\n\nFacts (JSON):\n"
                                            + json.dumps(facts, indent=2), THESIS_SCHEMA, label=f"researching {sym}")
            if not data:
                continue
            conv = int(max(1, min(5, int(data.get("conviction", 3)))))
            out[sym] = {"conviction": conv, "thesis": str(data.get("thesis", "")), "risks": data.get("risks") or [],
                        "invalidation": str(data.get("invalidation", ""))}
            with self.engine.begin() as c:
                c.execute(text("insert into lt_theses (run_id, symbol, agent_run_id, conviction, thesis, risks, "
                               "invalidation) values (:r, :s, :a, :c, :t, cast(:k as jsonb), :i) "
                               "on conflict (run_id, symbol) do nothing"),
                          {"r": run_id, "s": sym, "a": run.id, "c": conv, "t": out[sym]["thesis"][:4000],
                           "k": json.dumps([str(x) for x in out[sym]["risks"]][:6]), "i": out[sym]["invalidation"][:1000]})
        return out

    def _pm(self, run_id, snap, cfg, holdings, shortlist, by_symbol, theses, failing):
        key = "portfolio-manager"
        agent = snap.agents.get(key)
        if agent is None or not agent.enabled or self.reviewer._budget_exhausted(snap, key, datetime.now().astimezone()):
            return None, None
        capital = snap.firm.longterm_capital_inr
        cash = self.cash(capital)
        book = cash + sum(h.value for h in holdings.values())
        facts = {
            "book_value_inr": round(book, 2), "cash_inr": cash,
            "limits": {"max_holdings": cfg.max_holdings, "max_position_pct": cfg.max_position_pct,
                       "max_sector_pct": cfg.max_sector_pct, "min_cash_pct": cfg.min_cash_pct},
            "holdings": [{"symbol": h.symbol, "weight_pct": round(h.value / book * 100, 2) if book else 0,
                          "pnl_pct": round((h.price / h.avg_cost - 1) * 100, 2), "sector": sector_of(h.symbol),
                          "trend_broken": h.symbol in failing, "screen": by_symbol.get(h.symbol, ScreenRow(h.symbol, False)).metrics}
                         for h in holdings.values()],
            "shortlist": [{"symbol": s, "rank": by_symbol[s].rank, "sector": sector_of(s),
                           "metrics": by_symbol[s].metrics, "thesis": theses.get(s)} for s in shortlist],
        }
        run, data = self.reviewer._call(snap, key, agent, None, "research",
                                        "Propose this week's target portfolio.\n\nFacts (JSON):\n"
                                        + json.dumps(facts, indent=2, default=str), PM_SCHEMA,
                                        label="building the target portfolio")
        if not data:
            return None, None
        allowed = set(holdings) | set(shortlist)
        targets: list[Target] = []
        for p in data.get("positions") or []:
            sym = str(p.get("symbol", "")).upper().replace("NSE:", "")
            if sym not in allowed:
                continue
            w = float(p.get("target_weight_pct") or 0)
            action = str(p.get("action", "hold"))
            if action in ("exit", "skip"):
                w = 0.0
            targets.append(Target(sym, max(0.0, w), action, str(p.get("reason", ""))[:300]))
        # Holdings the PM did not mention are kept at their current weight.
        mentioned = {t.symbol for t in targets}
        for h in holdings.values():
            if h.symbol not in mentioned and book:
                targets.append(Target(h.symbol, round(h.value / book * 100, 3), "hold", "not mentioned: kept"))
        return targets, str(data.get("summary", ""))

    # ------------------------------------------------------------- storage
    def _save_screen(self, run_id: str, rows: list[ScreenRow], shortlisted: set[str]) -> None:
        with self.engine.begin() as c:
            for r in rows:
                c.execute(text("insert into lt_screens (run_id, symbol, rank, score, eligible, shortlisted, metrics) "
                               "values (:r, :s, :k, :sc, :e, :sh, cast(:m as jsonb))"),
                          {"r": run_id, "s": r.symbol, "k": r.rank, "sc": r.score, "e": r.eligible,
                           "sh": r.symbol in shortlisted, "m": json.dumps({**r.metrics, "reason": r.reason})})

    def _save_orders(self, run_id: str, orders: list[Order], cfg: LongTermConfig) -> None:
        with self.engine.begin() as c:
            # A new rebalance supersedes orders from earlier runs that have not filled.
            c.execute(text("update lt_orders set status = 'cancelled', decided_at = now(), decided_by = 'superseded' "
                           "where status in ('pending_approval', 'approved') and run_id is distinct from :r"),
                      {"r": run_id})
            for o in orders:
                needs = o.notional >= cfg.auto_approve_below_inr
                c.execute(text(
                    """
                    insert into lt_orders (run_id, symbol, side, qty, est_price, notional, target_weight_pct, action,
                      reason, status, approval_required, decided_at, decided_by)
                    values (:r, :s, :side, :q, :p, :n, :w, :a, :reason, :st, :req,
                      case when :req then null else now() end, case when :req then null else 'auto' end)
                    """),
                    {"r": run_id, "s": o.symbol, "side": o.side, "q": o.qty, "p": o.price, "n": o.notional,
                     "w": o.target_weight_pct, "a": o.action, "reason": o.reason[:500],
                     "st": "pending_approval" if needs else "approved", "req": needs})
                if needs:
                    c.execute(text("insert into activity_log (actor_type, actor_id, action, entity_kind, entity_key, "
                                   "details) values ('agent', 'portfolio-manager', 'longterm.approval_requested', "
                                   "'longterm', :s, cast(:d as jsonb))"),
                              {"s": o.symbol, "d": json.dumps({"side": o.side, "qty": o.qty, "notional": o.notional})})

    # ------------------------------------------------------------ execution
    def execute_approved(self, snap: Snapshot, quote, now: datetime) -> int:
        """Fill approved orders at the market (sells first, then buys within cash). `quote(symbol) -> price|None`."""
        with self.engine.connect() as c:
            orders = c.execute(text("select id, symbol, side, qty from lt_orders where status = 'approved' "
                                    "order by case side when 'SELL' then 0 else 1 end, created_at")).all()
        filled = 0
        for o in orders:
            px = quote(o.symbol)
            if not px:
                continue
            slip = px * snap.paper.slippage_bps / 10_000
            price = round(px + slip if o.side == "BUY" else px - slip, 2)
            charges = one_side(snap.paper, side=o.side, qty=o.qty, price=price)
            if o.side == "BUY" and o.qty * price + charges > self.cash(snap.firm.longterm_capital_inr):
                continue  # not enough cash yet (a sell may fill first next time)
            with self.engine.begin() as c:
                if o.side == "BUY":
                    c.execute(text(
                        """
                        insert into lt_holdings (symbol, qty, avg_cost, last_price, last_price_at)
                        values (:s, :q, :p, :p, :t)
                        on conflict (symbol) do update set
                          avg_cost = (lt_holdings.avg_cost * lt_holdings.qty + :p * :q) / (lt_holdings.qty + :q),
                          qty = lt_holdings.qty + :q, updated_at = now(), last_price = :p, last_price_at = :t
                        """), {"s": o.symbol, "q": o.qty, "p": price, "t": now})
                else:
                    held = c.execute(text("select qty from lt_holdings where symbol = :s for update"),
                                     {"s": o.symbol}).scalar_one_or_none()
                    if not held:
                        c.execute(text("update lt_orders set status = 'cancelled', decided_by = 'nothing to sell' "
                                       "where id = :id"), {"id": o.id})
                        continue
                    qty = min(int(held), int(o.qty))
                    if qty >= int(held):
                        c.execute(text("delete from lt_holdings where symbol = :s"), {"s": o.symbol})
                    else:
                        c.execute(text("update lt_holdings set qty = qty - :q, updated_at = now() where symbol = :s"),
                                  {"q": qty, "s": o.symbol})
                c.execute(text("update lt_orders set status = 'filled', fill_price = :p, filled_at = :t, "
                               "charges = :ch where id = :id"), {"p": price, "t": now, "ch": charges, "id": o.id})
            filled += 1
        return filled

    def mark(self, prices: dict[str, float], now: datetime) -> None:
        with self.engine.begin() as c:
            for s, p in prices.items():
                c.execute(text("update lt_holdings set last_price = :p, last_price_at = :t where symbol = :s"),
                          {"p": p, "t": now, "s": s})


def rebalance_due(now: datetime, day: str, hhmm: str, last_scheduled_start: datetime | None) -> bool:
    """True once the most recent weekly slot (day + time) has passed without a scheduled run since."""
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    h, m = (int(x) for x in hhmm.split(":"))
    target = days.index(day)
    d: date = now.date() - timedelta(days=(now.weekday() - target) % 7)
    slot = datetime(d.year, d.month, d.day, h, m, tzinfo=now.tzinfo)
    if slot > now:
        slot -= timedelta(days=7)
    return last_scheduled_start is None or last_scheduled_start < slot
