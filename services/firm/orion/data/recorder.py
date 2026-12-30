"""Market data recorder: keeps option and futures history that OpenAlgo forgets.

Expired contracts drop out of the broker's master contract list (Dhan via
OpenAlgo), after which their history cannot be fetched at all. Backtesting
options and commodities therefore depends on Orion recording contracts while
they are still live:

* end of day (`record_eod`): candles for the nearest option expiries (±N strikes
  around ATM, taken from the option chain), each options underlying, and the
  front MCX futures months;
* during the session (`snapshot_chains`): option-chain snapshots (IV, OI,
  bid/ask, Greeks) for the nearest expiry.

    uv run python -m orion.data.recorder            # one end-of-day pass now
    uv run python -m orion.data.recorder --chains   # one chain snapshot now

Only read endpoints are used, through the allowlisted client.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pandas as pd

from sqlalchemy import Engine, text

from orion.config.schema import RecorderConfig
from orion.data.candles import IST, CandleStore, parse_history
from orion.data.openalgo_client import OpenAlgoError, OpenAlgoReadClient

log = logging.getLogger("orion.recorder")

#: Index underlyings and where their options trade.
UNDERLYINGS: dict[str, tuple[str, str]] = {
    "NIFTY": ("NSE_INDEX", "NFO"),
    "BANKNIFTY": ("NSE_INDEX", "NFO"),
    "FINNIFTY": ("NSE_INDEX", "NFO"),
    "MIDCPNIFTY": ("NSE_INDEX", "NFO"),
    "NIFTYNXT50": ("NSE_INDEX", "NFO"),
    "SENSEX": ("BSE_INDEX", "BFO"),
    "BANKEX": ("BSE_INDEX", "BFO"),
    # MCX options are written on the commodity's futures; OpenAlgo's option chain takes the commodity name on MCX.
    "CRUDEOIL": ("MCX", "MCX"),
    "CRUDEOILM": ("MCX", "MCX"),
    "NATURALGAS": ("MCX", "MCX"),
    "NATURALGASM": ("MCX", "MCX"),
    "GOLD": ("MCX", "MCX"),
    "GOLDM": ("MCX", "MCX"),
    "SILVER": ("MCX", "MCX"),
    "SILVERM": ("MCX", "MCX"),
}



def exchanges_for(name: str) -> tuple[str, str]:
    """(exchange the underlying trades on, exchange its options trade on). Indices and MCX roots are listed in
    UNDERLYINGS; any other name is an NSE stock whose options trade on NFO."""
    return UNDERLYINGS.get(name.upper(), ("NSE", "NFO"))


def is_stock(name: str) -> bool:
    return name.upper() not in UNDERLYINGS


#: MCX mini contracts whose options can stand in for the full contract's (same price, smaller lot).
MCX_MINIS: dict[str, str] = {"CRUDEOIL": "CRUDEOILM", "NATURALGAS": "NATURALGASM"}


def compact_expiry(expiry: str) -> str:
    """'08-DEC-26' (expiry API) -> '08DEC26' (symbols, optionchain)."""
    return expiry.replace("-", "").upper()


def expiry_date(expiry: str) -> date:
    return datetime.strptime(expiry.replace("-", "").upper(), "%d%b%y").date()


#: Broker answers that mean the OpenAlgo broker session (Dhan token) is not valid: nothing can be recorded until
#: someone logs in to OpenAlgo again. Dhan tokens expire daily.
LOGIN_MARKERS = ("error 808", "authentication failed", "token invalid", "invalid token", "token expired",
                 "invalid access token", "not logged in", "session expired")

LOGIN_PROBLEM = "Broker login invalid: log in to OpenAlgo (the Dhan token has expired)"
NO_BARS = "No candles recorded"


def is_login_error(message: str) -> bool:
    m = message.lower()
    return any(k in m for k in LOGIN_MARKERS)


def cause(errors: list[str]) -> str | None:
    """One line for a run's errors, grouped by cause, e.g. "Broker login invalid ... (20 of 20 calls)"."""
    if not errors:
        return None
    if errors[0] == LOGIN_PROBLEM or errors[0].startswith(NO_BARS):
        return errors[0]
    login = sum(is_login_error(e) for e in errors)
    if login:
        rest = len(errors) - login
        return f"{LOGIN_PROBLEM} ({login} of {len(errors)} calls)" + (f"; {rest} other errors" if rest else "")
    return f"{len(errors)} errors · {errors[0]}"


@dataclass
class RecordResult:
    contracts: int = 0
    bars: int = 0
    snapshots: int = 0
    errors: list[str] = field(default_factory=list)
    series: int = 0                      # series asked for history (contract × interval)
    empty: int = 0                       # of those, how many came back with no bars at all
    login_failed: bool = False           # the broker session was invalid: nothing could be recorded
    at_risk: list[str] = field(default_factory=list)  # contracts expiring soon that this run failed to record

    @property
    def failed(self) -> bool:
        return self.login_failed or (self.series > 0 and self.bars == 0)


class Recorder:
    def __init__(self, client: OpenAlgoReadClient, engine: Engine, cfg: RecorderConfig):
        self.client = client
        self.engine = engine
        self.candles = CandleStore(engine)
        self.cfg = cfg

    # ------------------------------------------------------------- helpers
    def _pause(self) -> None:
        time.sleep(self.cfg.request_spacing_s)

    def _expiries(self, symbol: str, exchange: str, kind: str, n: int) -> list[str]:
        rows = self.client.call("expiry", {"symbol": symbol, "exchange": exchange, "instrumenttype": kind}) or []
        return sorted(rows, key=expiry_date)[:n]

    def _record_series(self, symbol: str, exchange: str, today: date, res: RecordResult) -> bool:
        """Fetch only what is missing: from the last stored bar, or `lookback_days_new` for a new contract.
        True when any bars came back."""
        got = 0
        for iv in self.cfg.intervals:
            last = self.candles.last_ts(symbol, exchange, iv)
            start = last.astimezone(IST).date() if last else today - timedelta(days=self.cfg.lookback_days_new)
            res.series += 1
            try:
                rows = self.client.history(symbol, exchange, iv, start.isoformat(),
                                           (today + timedelta(days=1)).isoformat())
                n = self.candles.upsert(symbol, exchange, iv, parse_history(rows))
                res.bars += n
                got += n
                if n == 0:
                    res.empty += 1  # an expired login can come back as an empty answer, not an error
            except OpenAlgoError as e:
                res.errors.append(f"{exchange}:{symbol} {iv}: {e}")
            self._pause()
        if got:
            res.contracts += 1
        return got > 0

    def broker_ok(self) -> str | None:
        """None when the broker session works; otherwise the reason. One quote for NIFTY needs a valid broker
        login (the option chain, unlike the expiry list, fails without one). Other failures (network, a
        timeout) do not stop a run: each call then reports its own error."""
        try:
            self.client.quotes("NIFTY", "NSE_INDEX")
        except OpenAlgoError as e:
            if is_login_error(str(e)):
                return f"{LOGIN_PROBLEM}. Broker said: {str(e)[:200]}"
        except Exception:  # noqa: BLE001 - not a login problem; let the run try
            return None
        return None

    def _login_failed(self, res: RecordResult, why: str, today: date) -> None:
        res.login_failed = True
        res.errors.insert(0, LOGIN_PROBLEM)
        res.errors.append(why)
        res.at_risk = self.expiring_soon(today)

    def expiring_soon(self, today: date, days: int = 2) -> list[str]:
        """Contracts the recorder follows that expire within `days`: their history is lost if they are not
        recorded before then. Read from the expiry list (which works without a broker login)."""
        out = []
        names = [(u, exchanges_for(u)[1], "options") for u in
                 [*self.cfg.option_underlyings, *self.cfg.mcx_option_underlyings, *self.cfg.stock_option_underlyings]]
        names += [(f, "MCX", "futures") for f in self.cfg.futures]
        for name, exchange, kind in names:
            try:
                n = self.cfg.option_expiries if kind == "options" else self.cfg.futures_months
                for x in self._expiries(name, exchange, kind, n):
                    if 0 <= (expiry_date(x) - today).days <= days:
                        out.append(f"{name} {x}" + (" FUT" if kind == "futures" else ""))
            except Exception:  # noqa: BLE001 - best effort
                continue
        return out

    def _chain(self, underlying: str, idx_exchange: str, expiry: str, strikes: int | None = None) -> dict:
        # optionchain returns the whole payload at top level (status, chain, atm_strike, ...)
        data = self.client.call("optionchain", {
            "underlying": underlying, "exchange": idx_exchange, "expiry_date": compact_expiry(expiry),
            "strike_count": strikes or self.cfg.strikes_each_side, "with_greeks": True,
        })
        return data if isinstance(data, dict) else {"chain": data}

    def _save_snapshot(self, underlying: str, exchange: str, expiry: str, payload: dict) -> None:
        with self.engine.begin() as c:
            c.execute(
                text(
                    """
                    insert into chain_snapshots (underlying, exchange, expiry, underlying_ltp, atm_strike,
                      forward_price, chain)
                    values (:u, :e, :x, :ltp, :atm, :fwd, cast(:chain as jsonb))
                    """
                ),
                {"u": underlying, "e": exchange, "x": expiry_date(expiry),
                 "ltp": payload.get("underlying_ltp"), "atm": payload.get("atm_strike"),
                 "fwd": payload.get("forward_price"), "chain": json.dumps(payload.get("chain", []))},
            )

    def _run_row(self, kind: str) -> str:
        with self.engine.begin() as c:
            return str(c.execute(text("insert into recorder_runs (kind) values (:k) returning id"),
                                 {"k": kind}).scalar_one())

    def _finish(self, run_id: str, res: RecordResult) -> None:
        with self.engine.begin() as c:
            c.execute(
                text("update recorder_runs set finished_at = now(), contracts = :c, bars = :b, snapshots = :s, "
                     "errors = cast(:e as jsonb) where id = :id"),
                {"c": res.contracts, "b": res.bars, "s": res.snapshots, "e": json.dumps(res.errors[:200]),
                 "id": run_id},
            )

    # ---------------------------------------------------------------- runs
    def record_eod(self, today: date | None = None) -> RecordResult:
        today = today or datetime.now(IST).date()
        res = RecordResult()
        run_id = self._run_row("eod")
        why = self.broker_ok()
        if why:
            self._login_failed(res, why, today)
            return self._done(run_id, res, "EOD recording")
        n = self.cfg.option_expiries
        option_sets = [(u, self.cfg.strikes_each_side, True, n) for u in self.cfg.option_underlyings]
        option_sets += [(u, self.cfg.mcx_strikes_each_side, False, n) for u in self.cfg.mcx_option_underlyings]
        # Stocks: monthly expiries only, so the nearest one covers the desk; fewer strikes keep the run short.
        option_sets += [(u, self.cfg.stock_strikes_each_side, True, 1) for u in self.cfg.stock_option_underlyings]
        for underlying, strikes, record_underlying, n_expiries in option_sets:
            idx_exchange, opt_exchange = exchanges_for(underlying)
            if record_underlying:  # indices and stocks; MCX futures are recorded below
                self._record_series(underlying, idx_exchange, today, res)
            try:
                expiries = self._expiries(underlying, opt_exchange, "options", n_expiries)
            except OpenAlgoError as e:
                res.errors.append(f"{underlying} expiries: {e}")
                continue
            for expiry in expiries:
                try:
                    payload = self._chain(underlying, idx_exchange, expiry, strikes)
                    self._save_snapshot(underlying, opt_exchange, expiry, payload)
                    res.snapshots += 1
                except OpenAlgoError as e:
                    res.errors.append(f"{underlying} {expiry} chain: {e}")
                    continue
                self._pause()
                for row in payload.get("chain", []):
                    for side in ("ce", "pe"):
                        sym = (row.get(side) or {}).get("symbol")
                        if sym:
                            self._record_series(sym, opt_exchange, today, res)
        for name in self.cfg.futures:
            try:
                expiries = self._expiries(name, "MCX", "futures", self.cfg.futures_months)
            except OpenAlgoError as e:
                res.errors.append(f"{name} expiries: {e}")
                continue
            for expiry in expiries:
                self._record_series(f"{name}{compact_expiry(expiry)}FUT", "MCX", today, res)
        if res.series and res.bars == 0:  # every answer empty: the broker is not serving data
            login = sum(is_login_error(e) for e in res.errors)
            res.errors.insert(0, f"{NO_BARS}: all {res.series} history requests came back empty"
                                 + (f" and {login} calls failed on the broker login" if login else "")
                                 + ". Check the OpenAlgo broker login.")
            res.at_risk = self.expiring_soon(today)
        return self._done(run_id, res, "EOD recording")

    def _done(self, run_id: str, res: RecordResult, what: str) -> RecordResult:
        self._finish(run_id, res)
        log.info("%s: %d contracts, %d bars (%d of %d series empty), %d snapshots, %d errors%s", what,
                 res.contracts, res.bars, res.empty, res.series, res.snapshots, len(res.errors),
                 " (broker login invalid)" if res.login_failed else "")
        return res

    def archive_chains(self, now: datetime | None = None) -> int:
        """Move chain snapshots older than `chain_keep_days` to Parquet (<candles_dir>/_chains/<underlying>/
        <YYYY-MM>.parquet) and delete them from the database. No-op without a candle directory."""
        from orion.settings import get_settings

        root = get_settings().candles_dir
        if not root:
            return 0
        cutoff = (now or datetime.now(IST)) - timedelta(days=self.cfg.chain_keep_days)
        with self.engine.connect() as c:
            df = pd.read_sql(text("select id, taken_at, underlying, exchange, expiry, underlying_ltp, atm_strike, "
                                  "forward_price, chain::text as chain from chain_snapshots where taken_at < :t "
                                  "order by taken_at"), c, params={"t": cutoff})
        if df.empty:
            return 0
        df["taken_at"] = pd.to_datetime(df["taken_at"], utc=True).dt.tz_convert(IST)
        base = Path(root) / "_chains"
        for (u, month), part in df.groupby([df["underlying"], df["taken_at"].dt.strftime("%Y-%m")]):
            path = base / u / f"{month}.parquet"
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                old = pd.read_parquet(path)
                part = pd.concat([old[~old["id"].isin(part["id"])], part])
            tmp = path.with_suffix(".tmp")
            part.sort_values("taken_at").to_parquet(tmp, compression="zstd", index=False)
            os.replace(tmp, path)
        with self.engine.begin() as c:
            c.execute(text("delete from chain_snapshots where id = any(:ids)"), {"ids": [int(i) for i in df["id"]]})
        log.info("Archived %d chain snapshots older than %s", len(df), cutoff.date())
        return len(df)

    def snapshot_chains(self, mcx: bool = False) -> RecordResult:
        """Nearest-expiry chain for each options underlying (IV/OI/spreads through the day); `mcx` for the
        commodity option underlyings during the evening session."""
        res = RecordResult()
        run_id = self._run_row("chain")
        why = self.broker_ok()
        if why:
            self._login_failed(res, why, datetime.now(IST).date())
            return self._done(run_id, res, "Chain snapshot")
        if mcx:
            names = [(u, self.cfg.mcx_strikes_each_side) for u in self.cfg.mcx_option_underlyings]
        else:
            names = [(u, None) for u in self.cfg.option_underlyings]
            names += [(u, self.cfg.stock_strikes_each_side) for u in self.cfg.stock_option_underlyings]
        for underlying, strikes in names:
            idx_exchange, opt_exchange = exchanges_for(underlying)
            try:
                expiry = self._expiries(underlying, opt_exchange, "options", 1)[0]
                self._save_snapshot(underlying, opt_exchange, expiry,
                                    self._chain(underlying, idx_exchange, expiry, strikes))
                res.snapshots += 1
            except (OpenAlgoError, IndexError) as e:
                res.errors.append(f"{underlying} chain: {e}")
            except httpx.TransportError as e:
                # The runner checks stops between snapshots: do not queue one long timeout per underlying.
                res.errors.append(f"{underlying} chain: {str(e) or type(e).__name__}; skipped the rest")
                break
            self._pause()
        return self._done(run_id, res, "Chain snapshot")


def main() -> None:
    from orion.config.store import ConfigStore, seed_defaults
    from orion.db import get_engine

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chains", action="store_true", help="Take one chain snapshot instead of the EOD pass.")
    args = ap.parse_args()
    engine = get_engine()
    store = ConfigStore(engine)
    seed_defaults(store)
    cfg = RecorderConfig.model_validate(store.get("recorder").data)
    with OpenAlgoReadClient() as client:
        rec = Recorder(client, engine, cfg)
        res = rec.snapshot_chains() if args.chains else rec.record_eod()
    print(f"{res.contracts} contracts, {res.bars} bars ({res.empty} of {res.series} series empty), "
          f"{res.snapshots} snapshots, {len(res.errors)} errors")
    if res.at_risk:
        print("  expiring soon and not recorded:", ", ".join(res.at_risk))
    for e in res.errors[:20]:
        print("  !", e)


if __name__ == "__main__":
    main()
