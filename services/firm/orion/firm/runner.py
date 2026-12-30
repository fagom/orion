"""The live firm: scans each desk at its bar closes, watches open paper positions,
runs the account guard, and records market data, all on its own.

Runs inside the API process when the app is started with `./orion start`
(ORION_RUN_FIRM=1), or standalone:

    uv run python -m orion.firm.runner

Config is re-read every step, so dashboard changes apply at the next boundary
(a scan already running finishes on the config it started with). OpenAlgo is
only ever read.
"""

from __future__ import annotations

import logging
import signal
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from sqlalchemy import Engine, text

from orion.config.schema import (AccountGuardConfig, CryptoConfig, LongTermConfig, RecorderConfig, SwingConfig,
                                 TrendConfig)
from orion.config.snapshot import load_snapshot
from orion.config.store import ConfigStore, seed_defaults
from orion.data.candles import IST, CandleStore, interval_delta
from orion.crypto.desk import CryptoDesk, last_closed_bar
from orion.crypto.live import live_market as crypto_market
from orion.data.openalgo_client import OpenAlgoError, OpenAlgoReadClient, crypto_client, crypto_configured
from orion.data.quote_stream import QuoteStream
from orion.data.recorder import Recorder, is_stock
from orion.db import get_engine
from orion.firm.instruments import LiveExpiries, LiveOptionPicker
from orion.firm.intraday import IntradayEngine
from orion.firm.journal import write_journal
from orion.firm.ledger import DbLedger
from orion.firm.option_chain import LiveChainSource
from orion.firm.market import OpenAlgoMarket
from orion.firm.review import Reviewer
from orion.firm.stock_checks import NseBanList
from orion.notify.alerts import TradeAlerts
from orion.notify.push import Pusher
from orion.llm.gateway import AnthropicAdapter, Gateway
from orion.longterm.desk import LongTermDesk, rebalance_due
from orion.research.researcher import Researcher
from orion.trend.desk import TrendDesk
from orion.trend.live import live_market
from orion.swing.desk import SwingDesk
from orion.risk.guard import AccountGuard, account_watch_due
from orion.settings import get_settings

log = logging.getLogger("orion.runner")


def _hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def build_reviewer(ledger, on_activity=None) -> Reviewer | None:
    key = get_settings().anthropic_api_key.get_secret_value()
    if not key:
        log.warning("ORION_ANTHROPIC_API_KEY is not set: agent review falls back to the strict threshold")
        return None
    return Reviewer(Gateway({"anthropic": AnthropicAdapter(key)}), ledger, on_activity)


class Holidays:
    """Exchange holidays from OpenAlgo, fetched once per year. MCX and NSE close on different days."""

    def __init__(self, client: OpenAlgoReadClient):
        self.client = client
        self._by_year: dict[int, list[dict]] = {}

    def is_trading_day(self, d: date, exchange: str = "NSE") -> bool:
        if d.weekday() >= 5:
            return False
        if d.year not in self._by_year:
            try:
                rows = self.client.holidays(d.year) or []
                self._by_year[d.year] = [r for r in rows if isinstance(r, dict)]
            except OpenAlgoError as e:
                log.warning("Holiday calendar unavailable (%s); assuming %s is a trading day", e, d)
                return True
        segment = "MCX" if exchange == "MCX" else "NSE"
        return not any(r.get("date") == d.isoformat() and segment in (r.get("closed_exchanges") or [])
                       for r in self._by_year[d.year])


def recording_due(now: datetime, eod_time: str, last_eod: datetime | None) -> bool:
    """True when the most recent weekday recording time has passed without a finished EOD recording since.
    Catches up after the machine was off at the scheduled time."""
    t = _hhmm(eod_time)
    d = now.date()
    while True:
        slot = datetime.combine(d, t, IST)
        if d.weekday() < 5 and slot <= now:
            break
        d -= timedelta(days=1)
    return last_eod is None or last_eod < slot


def paper_capital(snap) -> float:
    """Total capital of the enabled intraday paper desks."""
    return sum(snap.desk_capital(k) for k, d in snap.desks.items() if d.enabled and d.book == "intraday")


@dataclass
class RunnerStatus:
    started_at: datetime | None = None
    last_step_at: datetime | None = None
    last_error: str | None = None
    live_desks: list[str] = field(default_factory=list)
    last_scan: dict[str, str] = field(default_factory=dict)
    last_guard_at: datetime | None = None
    last_record_at: datetime | None = None
    last_journal_at: datetime | None = None
    running: bool = False
    #: what is happening right now: "agent-key" or "desk:key" -> {"doing": str, "since": iso}
    activity: dict[str, dict] = field(default_factory=dict)

    def set_activity(self, who: str, doing: str | None) -> None:
        if doing is None:
            self.activity.pop(who, None)
        else:
            self.activity[who] = {"doing": doing, "since": datetime.now(IST).isoformat()}

    def as_dict(self) -> dict:
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        return {"running": self.running, "started_at": iso(self.started_at), "last_step_at": iso(self.last_step_at),
                "last_error": self.last_error, "live_desks": self.live_desks, "last_scan": self.last_scan,
                "last_guard_at": iso(self.last_guard_at), "last_record_at": iso(self.last_record_at),
                "last_journal_at": iso(self.last_journal_at), "activity": dict(self.activity)}


#: MCX hours for option-chain snapshots (the commodity options desk's session, from the morning open).
MCX_OPTIONS_OPEN, MCX_OPTIONS_CLOSE = "09:00", "23:30"


def chain_slot(session_open: datetime, now: datetime, every_min: int) -> datetime:
    """The latest clock-aligned slot at or before `now`: open, open+N, open+2N… (09:15, 09:30, 09:45 for 15)."""
    step = timedelta(minutes=every_min)
    return session_open + ((now - session_open) // step) * step


TRACE_KEEP_DAYS = 30  # scan_runs.trace older than this is cleared nightly


class FirmRunner:
    def __init__(self, engine: Engine | None = None):
        self.engine = engine or get_engine()
        self.store = ConfigStore(self.engine)
        seed_defaults(self.store)
        self.client = OpenAlgoReadClient()
        self.ledger = DbLedger(self.engine, mode="live")
        self.status = RunnerStatus()
        self.reviewer = build_reviewer(self.ledger, self.status.set_activity)
        self.alerts = TradeAlerts(self.store, Pusher(self.engine, get_settings().push_subject))
        settings = get_settings()
        self.quotes = QuoteStream(settings.openalgo_ws_url, settings.openalgo_api_key.get_secret_value())
        self.quotes.start()
        self.firm = IntradayEngine(self.ledger,
                                   OpenAlgoMarket(self.client, CandleStore(self.engine), stream=self.quotes),
                                   self.reviewer, LiveExpiries(self.client), LiveOptionPicker(self.client),
                                   on_activity=self.status.set_activity, on_trade=self.alerts.on_trade,
                                   chains=LiveChainSource(self.client, self.engine), bans=NseBanList())
        self.guard = AccountGuard(self.client, self.ledger, self.engine)
        self.holidays = Holidays(self.client)
        self._journaled: set[tuple[date, str]] = set()
        self._chain_alerted: date | None = None
        self.longterm = LongTermDesk(self.engine, self.client, self.reviewer)
        self.trend = TrendDesk(self.engine, live_market(self.client),
                               is_trading_day=lambda d: self.holidays.is_trading_day(d, "NSE"))
        self._trd_thread: threading.Thread | None = None
        self._trd_last_try = datetime.min.replace(tzinfo=IST)
        self._trd_last_act = datetime.min.replace(tzinfo=IST)
        self._trd_last_mark = datetime.min.replace(tzinfo=IST)
        self.swing = SwingDesk(self.engine, is_trading_day=lambda d: self.holidays.is_trading_day(d, "NSE"))
        self._sw_thread: threading.Thread | None = None
        self._sw_last_try = datetime.min.replace(tzinfo=IST)
        self._sw_last_fill = datetime.min.replace(tzinfo=IST)
        self._sw_last_mark = datetime.min.replace(tzinfo=IST)
        self._sw_exited: date | None = None
        # crypto trend desk: the second (crypto) OpenAlgo instance, 24/7, no holiday calendar
        self.crypto_client = crypto_client() if crypto_configured() else None
        self.crypto = CryptoDesk(self.engine, crypto_market(self.crypto_client) if self.crypto_client else None,
                                 self.reviewer, on_event=self._crypto_event)
        self._cr_thread: threading.Thread | None = None
        self._cr_last_try = datetime.min.replace(tzinfo=IST)
        self._cr_last_mon = datetime.min.replace(tzinfo=IST)
        self._lt_thread: threading.Thread | None = None
        self.researcher = Researcher(self.engine, self.reviewer, lot_sizes=self._stock_lots)
        self._rs_thread: threading.Thread | None = None
        self._rs_last_try = datetime.min.replace(tzinfo=IST)
        self._last_lt_fill = datetime.min.replace(tzinfo=IST)
        self._last_lt_mark = datetime.min.replace(tzinfo=IST)
        self.stop_event = threading.Event()
        self._scanned: dict[str, datetime] = {}
        self._last_check = datetime.min.replace(tzinfo=IST)
        self._last_guard = datetime.min.replace(tzinfo=IST)
        # The last clock slot (e.g. 09:30) that got a chain snapshot; persisted so restarts don't re-snapshot.
        with self.engine.connect() as c:
            last_chain = c.execute(text("select max(started_at) from recorder_runs where kind = 'chain'")).scalar_one()
        self._chain_slot: datetime | None = last_chain.astimezone(IST) if last_chain else None
        self._mcx_chain_slot: datetime | None = None

    # ---------------------------------------------------------------- loop
    def run_forever(self) -> None:
        self.status.running, self.status.started_at = True, datetime.now(IST)
        log.info("Orion firm runner started")
        try:
            while not self.stop_event.is_set():
                sleep_s = 1.0
                try:
                    sleep_s = self.step(datetime.now(IST))
                    self.status.last_error = None
                except Exception as e:
                    log.exception("Runner step failed; continuing")
                    self.status.last_error = f"{type(e).__name__}: {e}"[:500]
                self.status.last_step_at = datetime.now(IST)
                self.stop_event.wait(sleep_s)
        finally:
            self.status.running = False
            self.client.close()
            if self.crypto_client is not None:
                self.crypto_client.close()
            log.info("Orion firm runner stopped")

    def step(self, now: datetime) -> float:
        """One pass. Returns seconds to sleep before the next."""
        snap = load_snapshot(self.store)
        rec_cfg = RecorderConfig.model_validate(self.store.get("recorder").data)
        guard_cfg = AccountGuardConfig.model_validate(self.store.get("guard").data)

        # 1. data recorder (expired contracts vanish from the broker overnight)
        if rec_cfg.enabled and recording_due(now, rec_cfg.eod_time, self._last_eod()):
            rec = Recorder(self.client, self.engine, rec_cfg)
            self.alerts.on_recorder(rec.record_eod(now.date()), "eod")
            rec.archive_chains(now)
            self.status.last_record_at = now
            self._prune_traces()

        # 2. which desks are in session (each desk has its own hours and exchange holidays)
        live: dict[str, datetime] = {}
        for key, desk in snap.desks.items():
            if not desk.enabled or desk.book != "intraday":
                continue
            ses = snap.session(key)
            d_open = datetime.combine(now.date(), _hhmm(ses.open), IST)
            d_close = datetime.combine(now.date(), _hhmm(ses.close), IST)
            if d_open <= now <= d_close + timedelta(minutes=1) and self.holidays.is_trading_day(now.date(),
                                                                                               desk.exchange):
                live[key] = d_open
        self.status.live_desks = sorted(live)
        nse_open = datetime.combine(now.date(), _hhmm(snap.firm.market_open), IST)
        nse_close = datetime.combine(now.date(), _hhmm(snap.firm.market_close), IST)
        nse_session = nse_open <= now <= nse_close and self.holidays.is_trading_day(now.date(), "NSE")

        if rec_cfg.enabled and nse_session and rec_cfg.chain_snapshot_min > 0:
            slot = chain_slot(nse_open, now, rec_cfg.chain_snapshot_min)
            if self._chain_slot is None or self._chain_slot < slot:
                self._chain_slot = slot
                self._chain_alert(Recorder(self.client, self.engine, rec_cfg).snapshot_chains(), now)
        mcx_open = datetime.combine(now.date(), _hhmm(MCX_OPTIONS_OPEN), IST)
        mcx_close = datetime.combine(now.date(), _hhmm(MCX_OPTIONS_CLOSE), IST)
        if (rec_cfg.enabled and rec_cfg.chain_snapshot_min > 0 and rec_cfg.mcx_option_underlyings
                and mcx_open <= now <= mcx_close and self.holidays.is_trading_day(now.date(), "MCX")):
            slot = chain_slot(mcx_open, now, rec_cfg.chain_snapshot_min)
            if self._mcx_chain_slot is None or self._mcx_chain_slot < slot:
                self._mcx_chain_slot = slot
                self._chain_alert(Recorder(self.client, self.engine, rec_cfg).snapshot_chains(mcx=True), now)

        # 2a. long-term desk: weekly rebalance in its own thread; fills and marks during NSE hours
        lt_cfg = LongTermConfig.model_validate(self.store.get("longterm").data)
        if lt_cfg.enabled:
            self._longterm(snap, lt_cfg, now, nse_session)

        # 2a''. strategy researcher: a weekly study of the options desks, in its own thread
        if (now - self._rs_last_try).total_seconds() >= 60:
            self._rs_last_try = now
            self._research(snap, now)

        # 2a'. index trend desk: daily closes after the session; exits, rolls and entries near the next close
        trd_cfg = TrendConfig.model_validate(self.store.get("trend").data)
        if trd_cfg.enabled:
            self._trend(snap, trd_cfg, now, nse_session)

        # 2b. post-results desk: nightly bhavcopy scan; next-morning entries; exits on the last session
        sw_cfg = SwingConfig.model_validate(self.store.get("swing").data)
        if sw_cfg.enabled:
            self._swing(snap, sw_cfg, now, nse_session)

        # 2b'. crypto trend desk: each 4h bar close, and stop checks every minute, around the clock
        cr_cfg = CryptoConfig.model_validate(self.store.get("crypto").data)
        if cr_cfg.enabled and self.crypto.market is not None:
            self._crypto(snap, cr_cfg, now)

        # 2c. trade journal after each session closes (NSE, then MCX)
        for slot in (snap.routines.eod_journal_time, snap.routines.evening_journal_time):
            if now.weekday() < 5 and now.time() >= _hhmm(slot) and (now.date(), slot) not in self._journaled:
                self._journaled.add((now.date(), slot))
                res = write_journal(self.engine, self.reviewer, snap, now)
                self.status.last_journal_at = now
                log.info("Journal %s: %d entries written, %d failed%s", slot, res.written, res.failed,
                         f" ({res.skipped_reason})" if res.skipped_reason else "")

        has_open = bool(self.ledger.open_positions())

        # 3. account guard: the day's hard stop. Runs through exchange hours (MCX into the evening), not just
        #    while a desk is in session, so the real account's P&L stays current.
        watching = account_watch_due(guard_cfg, now, self.holidays.is_trading_day)
        if guard_cfg.enabled and (live or has_open or watching) \
                and (now - self._last_guard).total_seconds() >= guard_cfg.check_every_s:
            self._last_guard = now
            res = self.guard.check(guard_cfg, now, flatten=lambda: self.firm.flatten(snap, now),
                                   paper_capital=paper_capital(snap))
            self.status.last_guard_at = now
            if res.halted:
                log.warning("TRADING HALTED for %s: %s (closed %d paper positions)", now.date(), res.reason,
                            res.flattened)
                self.alerts.on_halt(res.reason or "Loss limit reached", res.flattened)

        if not live and not has_open:
            return min(30.0, guard_cfg.check_every_s) if watching else 30.0

        # 4. positions: stops, targets, square-off
        open_pairs = [(p.symbol, p.exchange) for p in self.ledger.open_positions()] if has_open else []
        self.quotes.watch(open_pairs)
        # With a live tick for every open position, check stops and targets every 2 s; otherwise poll on the
        # configured interval (REST).
        streamed = bool(open_pairs) and all(self.quotes.last(s, e) for s, e in open_pairs)
        every = min(2, snap.routines.quote_poll_s) if streamed else snap.routines.quote_poll_s
        if has_open and (now - self._last_check).total_seconds() >= every:
            for pid in self.firm.monitor(snap, now):
                log.info("Closed position %s", pid)
            self._last_check = now

        # 5. scans at each desk's bar close
        for key, d_open in live.items():
            desk = snap.desks[key]
            step = interval_delta(desk.timeframe)
            boundary = d_open + ((now - d_open) // step) * step
            due = boundary > d_open and now >= boundary + timedelta(seconds=snap.routines.scan_delay_s)
            if due and self._scanned.get(key) != boundary:
                self._scanned[key] = boundary
                res = self.firm.scan(snap, key, now)
                self.status.last_scan[key] = now.isoformat()
                log.info("Scan %s @%s: %d symbols, %d candidates, %d decisions%s", key, boundary.strftime("%H:%M"),
                         res.symbols, res.candidates, len(res.decisions),
                         f", {len(res.errors)} errors" if res.errors else "")
        return 1.0

    def start_longterm_run(self, snap, cfg: LongTermConfig, trigger: str) -> bool:
        """Start a rebalance in the background unless one is already running."""
        if self._lt_thread is not None and self._lt_thread.is_alive():
            return False

        def work():
            self.status.set_activity("desk:longterm", "rebalancing")
            try:
                res = self.longterm.run(snap, cfg, datetime.now(IST), trigger)
                log.info("Long-term rebalance (%s): %d screened, %d shortlisted, %d orders, mode %s%s", trigger,
                         res.screened, res.shortlisted, len(res.orders), res.mode,
                         f", error: {res.error}" if res.error else "")
            finally:
                self.status.set_activity("desk:longterm", None)

        self._lt_thread = threading.Thread(target=work, name="orion-longterm", daemon=True)
        self._lt_thread.start()
        return True

    def start_research(self, snap, trigger: str) -> bool:
        """Start a strategy study in the background unless one is already running."""
        if self._rs_thread is not None and self._rs_thread.is_alive():
            return False

        def work():
            res = self.researcher.study(snap, snap.research, datetime.now(IST), trigger)
            log.info("Strategy research (%s): %s, proposals %s: %s", trigger, res.status, res.proposals or "none",
                     res.summary[:200])

        self._rs_thread = threading.Thread(target=work, name="orion-research", daemon=True)
        self._rs_thread.start()
        return True

    def _research(self, snap, now: datetime) -> None:
        with self.engine.connect() as c:
            last = c.execute(text("select max(started_at) from rs_runs where trigger = 'schedule'")).scalar_one()
        # Before the first study, wait for the next slot rather than starting at whatever hour Orion was started.
        if rebalance_due(now, snap.research.day, snap.research.time, last or self.status.started_at or now):
            self.start_research(snap, "schedule")

    def _stock_lots(self, desk) -> dict[str, float]:
        """Lot sizes of a desk's stocks from the broker, or from the last trade when it does not answer. A stock
        with neither is left out of the replay."""
        picker, out = LiveOptionPicker(self.client), {}
        for name in (w for w in desk.watchlist if is_stock(w)):
            try:
                found = picker.pick(name, "BUY", 0.0, datetime.now(IST), desk)
                if found is not None and found.lot_size > 1:
                    out[name.upper()] = found.lot_size
                    continue
            except Exception as e:  # noqa: BLE001 - the last trade's lot size will do
                log.warning("Strategy research: no lot size for %s from the broker (%s)", name, e)
            with self.engine.connect() as c:
                mult = c.execute(text("select multiplier from positions where underlying = :u and instrument = "
                                      "'options' and mode = 'live' order by opened_at desc limit 1"),
                                 {"u": name}).scalar_one_or_none()
            if mult:
                out[name.upper()] = float(mult)
        return out

    def _longterm(self, snap, cfg: LongTermConfig, now: datetime, nse_session: bool) -> None:
        with self.engine.connect() as c:
            last = c.execute(text("select max(started_at) from lt_runs where trigger = 'schedule'")).scalar_one()
        if rebalance_due(now, cfg.rebalance_day, cfg.rebalance_time, last):
            self.start_longterm_run(snap, cfg, "schedule")
        if not nse_session:
            return
        open_t = datetime.combine(now.date(), _hhmm(snap.firm.market_open), IST)
        if now >= open_t + timedelta(minutes=5) and (now - self._last_lt_fill).total_seconds() >= 60:
            self._last_lt_fill = now

            def quote(sym: str) -> float | None:
                try:
                    q = self.client.quotes(sym, "NSE")
                    return float(q.get("ltp")) if isinstance(q, dict) and q.get("ltp") else None
                except OpenAlgoError:
                    return None

            n = self.longterm.execute_approved(snap, quote, now)
            if n:
                log.info("Long-term book: filled %d orders", n)
        if (now - self._last_lt_mark).total_seconds() >= 900:
            self._last_lt_mark = now
            held = list(self.longterm.holdings())
            if held:
                try:
                    data = self.client.multiquotes([(h, "NSE") for h in held])
                    rows = data if isinstance(data, list) else data.get("results", [])
                    self.longterm.mark({r["symbol"]: float(r["data"]["ltp"]) for r in rows
                                        if r.get("symbol") and (r.get("data") or {}).get("ltp")}, now)
                except OpenAlgoError as e:
                    log.warning("Could not mark long-term holdings: %s", e)

    def start_trend_eval(self, cfg: TrendConfig, d: date, trigger: str) -> bool:
        """Evaluate the index trend at day d's close in the background unless one is already running."""
        if self._trd_thread is not None and self._trd_thread.is_alive():
            return False
        version = self.store.get("trend").version

        def work():
            self.status.set_activity("desk:trend", "reading index closes")
            try:
                res = self.trend.evaluate(cfg, d, trigger, version)
                log.info("Index trend %s (%s): %s, %d signals%s", d, trigger, res.status, res.signals,
                         f" ({res.note})" if res.note else "")
            finally:
                self.status.set_activity("desk:trend", None)

        self._trd_thread = threading.Thread(target=work, name="orion-trend", daemon=True)
        self._trd_thread.start()
        return True

    def _trend(self, snap, cfg: TrendConfig, now: datetime, nse_session: bool) -> None:
        today = now.date()
        if (self.holidays.is_trading_day(today, "NSE") and now.time() >= _hhmm(cfg.scan_time)
                and (now - self._trd_last_try).total_seconds() >= 900 and not self.trend.evaluated(today)):
            self._trd_last_try = now
            self.start_trend_eval(cfg, today, "schedule")
        if not nse_session:
            return
        if now.time() >= _hhmm(cfg.entry_time) and (now - self._trd_last_act).total_seconds() >= 60:
            self._trd_last_act = now
            try:
                done = self.trend.act(cfg, snap.paper, now)
                if any(done.values()):
                    log.info("Index trend: %s", done)
            except Exception:  # never let the desk stop the runner
                log.exception("Index trend: trading step failed")
        if (now - self._trd_last_mark).total_seconds() >= 900:
            self._trd_last_mark = now
            self.trend.mark(now)
    def start_swing_scan(self, cfg: SwingConfig, d: date, trigger: str) -> bool:
        """Run the post-results scan for day `d` in the background unless one is already running."""
        if self._sw_thread is not None and self._sw_thread.is_alive():
            return False
        version = self.store.get("swing").version

        def work():
            self.status.set_activity("desk:swing", "scanning bhavcopy")
            try:
                res = self.swing.scan(cfg, d, trigger, version)
                log.info("Post-results scan %s (%s): %s, %d signals%s", d, trigger, res.status, res.signals,
                         f" ({res.note})" if res.note else "")
            finally:
                self.status.set_activity("desk:swing", None)

        self._sw_thread = threading.Thread(target=work, name="orion-swing", daemon=True)
        self._sw_thread.start()
        return True

    def _crypto_event(self, event: dict) -> None:
        if CryptoConfig.model_validate(self.store.get("crypto").data).alerts:
            self.alerts.on_crypto(event)

    def start_crypto_run(self, snap, cfg: CryptoConfig, now: datetime, trigger: str, *, evaluate: bool = True,
                         monitor: bool = False) -> bool:
        """Evaluate the newest closed bar and/or check stops, in the background, unless a run is in progress."""
        if self._cr_thread is not None and self._cr_thread.is_alive():
            return False
        version = self.store.get("crypto").version

        def work():
            self.status.set_activity("desk:crypto", "reading 4h bars" if evaluate else "checking stops")
            try:
                if evaluate:
                    res = self.crypto.evaluate(cfg, snap, now, trigger, version)
                    if res.status != "succeeded" or res.signals:
                        log.info("Crypto bar %s (%s): %s, %d signals%s", last_closed_bar(cfg, now), trigger,
                                 res.status, res.signals, f" ({res.note})" if res.note else "")
                if monitor:
                    n = self.crypto.monitor(cfg, now)
                    if n:
                        log.info("Crypto: %d position(s) stopped out", n)
            except Exception:  # never let the desk stop the runner
                log.exception("Crypto desk step failed")
            finally:
                self.status.set_activity("desk:crypto", None)

        self._cr_thread = threading.Thread(target=work, name="orion-crypto", daemon=True)
        self._cr_thread.start()
        return True

    def _crypto(self, snap, cfg: CryptoConfig, now: datetime) -> None:
        due_eval = (now - self._cr_last_try).total_seconds() >= 60
        due_mon = (now - self._cr_last_mon).total_seconds() >= 60
        if not (due_eval or due_mon):
            return
        if due_eval:
            self._cr_last_try = now
            due_eval = not self.crypto.evaluated(last_closed_bar(cfg, now))
        if due_mon:
            self._cr_last_mon = now
        if due_eval or due_mon:
            self.start_crypto_run(snap, cfg, now, "schedule", evaluate=due_eval, monitor=due_mon)

    def _swing_quote(self, symbol: str) -> dict | None:
        try:
            q = self.client.quotes(symbol, "NFO")
            return q if isinstance(q, dict) else None
        except OpenAlgoError as e:
            log.warning("Post-results desk: no quote for %s (%s)", symbol, e)
            return None

    def _swing(self, snap, cfg: SwingConfig, now: datetime, nse_session: bool) -> None:
        today = now.date()
        trading_today = self.holidays.is_trading_day(today, "NSE")
        if (trading_today and now.time() >= _hhmm(cfg.scan_time)
                and (now - self._sw_last_try).total_seconds() >= 900 and not self.swing.scanned(today)):
            self._sw_last_try = now
            self.start_swing_scan(cfg, today, "schedule")
        if not nse_session:
            return
        if now.time() >= _hhmm(cfg.entry_time) and (now - self._sw_last_fill).total_seconds() >= 60:
            self._sw_last_fill = now
            n = self.swing.fill(cfg, now, self._swing_quote)
            if n:
                log.info("Post-results desk: opened %d positions", n)
        if now.time() >= _hhmm(cfg.exit_time) and self._sw_exited != today:
            self._sw_exited = today
            n = self.swing.exit_due(cfg, snap.paper, now, self._swing_quote)
            if n:
                log.info("Post-results desk: closed %d positions", n)
        if (now - self._sw_last_mark).total_seconds() >= 900:
            self._sw_last_mark = now
            self.swing.mark(now, self._swing_quote)

    def _prune_traces(self, keep_days: int = TRACE_KEEP_DAYS) -> None:
        """Scan traces are for looking at recent sessions; keep the scan rows, drop old step lists."""
        try:
            with self.engine.begin() as c:
                c.execute(text("update scan_runs set trace = null, trace_summary = null where trace is not null "
                               "and started_at < now() - make_interval(days => :d)"), {"d": keep_days})
        except Exception:
            log.exception("Could not prune old scan traces")

    def _chain_alert(self, res, now: datetime) -> None:
        """Chain snapshots run every few minutes: alert on the first failed one of the day only."""
        if res.failed and self._chain_alerted != now.date():
            self._chain_alerted = now.date()
            self.alerts.on_recorder(res, "chain")

    def _last_eod(self) -> datetime | None:
        with self.engine.connect() as c:
            return c.execute(text(
                "select max(started_at) from recorder_runs where kind = 'eod' and finished_at is not null"
            )).scalar_one()

    # ------------------------------------------------------------ threading
    def start_thread(self) -> threading.Thread:
        t = threading.Thread(target=self.run_forever, name="orion-firm", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self.stop_event.set()


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    runner = FirmRunner()
    signal.signal(signal.SIGINT, lambda *_: runner.stop())
    signal.signal(signal.SIGTERM, lambda *_: runner.stop())
    runner.run_forever()


if __name__ == "__main__":
    run()
