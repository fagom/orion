"""What a desk actually trades: turns a watchlist name into a tradable instrument.

Equity desks trade the name itself. Futures desks trade the front-month
contract of the named underlying (CRUDEOIL -> CRUDEOIL18DEC26FUT), rolling to
the next month `roll_days_before_expiry` days before expiry, sized in lots with
the contract multiplier from the contract specs.

Options desks scan the underlying itself (NIFTY on NSE_INDEX, RELIANCE on NSE); when a signal fires,
an OptionPicker chooses the contract to buy: a call for long signals, a put for
short signals, at the desk's strike offset on the nearest expiry that is not too
close to expiry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from sqlalchemy import Engine, text

from orion.data.candles import CandleStore
from orion.config.schema import DeskConfig
from orion.config.snapshot import Snapshot
from orion.data.openalgo_client import OpenAlgoReadClient
from orion.data.recorder import exchanges_for, expiry_date, is_stock
from orion.data.sectors import sector_of

_FUT = re.compile(r"^(?P<root>[A-Z0-9&]+?)(?P<exp>\d{2}[A-Z]{3}\d{2})FUT$")


@dataclass(frozen=True)
class Tradable:
    underlying: str
    symbol: str
    exchange: str
    instrument: str  # equity | futures
    multiplier: float
    group: str
    expiry: date | None = None


class ExpirySource(Protocol):
    def expiries(self, underlying: str, exchange: str, today: date) -> list[date]: ...


class LiveExpiries:
    """Contract months from OpenAlgo's expiry endpoint, cached per day."""

    def __init__(self, client: OpenAlgoReadClient):
        self.client = client
        self._cache: dict[tuple[str, str, date], list[date]] = {}

    def expiries(self, underlying, exchange, today):
        key = (underlying, exchange, today)
        if key not in self._cache:
            rows = self.client.call("expiry", {"symbol": underlying, "exchange": exchange,
                                               "instrumenttype": "futures"}) or []
            self._cache[key] = sorted(expiry_date(r) for r in rows)
        return self._cache[key]


class RecordedExpiries:
    """Contract months the recorder has stored (for replays of past sessions)."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self._cache: dict[tuple[str, str], list[date]] = {}

    def expiries(self, underlying, exchange, today):
        key = (underlying, exchange)
        if key not in self._cache:
            symbols = CandleStore(self.engine).symbols(exchange, underlying, "FUT")
            exps = []
            for s in symbols:
                m = _FUT.match(s)
                if m and m.group("root") == underlying:
                    exps.append(expiry_date(m.group("exp")))
            self._cache[key] = sorted(exps)
        return self._cache[key]


class StaticExpiries:
    """Fixed contract months (tests)."""

    def __init__(self, by_underlying: dict[str, list[date]]):
        self.by_underlying = by_underlying

    def expiries(self, underlying, exchange, today):
        return sorted(self.by_underlying.get(underlying, []))


def front_month(expiries: list[date], today: date, roll_days: int) -> date | None:
    """First contract month at least `roll_days` days from expiry."""
    for exp in sorted(expiries):
        if (exp - today).days >= roll_days:
            return exp
    return None


def option_group(underlying: str) -> str:
    """Risk-gate group for an option position: per index or commodity, and per sector for stocks, so the
    group caps keep a stock-options book from stacking one sector (two bank stocks count as one group)."""
    return f"options:{sector_of(underlying.upper())}" if is_stock(underlying) else f"options:{underlying}"


def futures_symbol(root: str, expiry: date) -> str:
    return f"{root}{expiry.strftime('%d%b%y').upper()}FUT"


def resolve(snap: Snapshot, desk: DeskConfig, name: str, now: datetime,
            expiries: ExpirySource | None) -> Tradable | None:
    if desk.instrument == "equity":
        return Tradable(name, name, desk.exchange, "equity", 1.0, sector_of(name))
    if desk.instrument == "options" and desk.exchange == "MCX":
        # MCX options are written on the futures: the desk scans the front-month future, and the option is
        # picked when a signal fires.
        spec = snap.contracts.get(name.upper())
        if spec is None or expiries is None:
            return None
        exp = front_month(expiries.expiries(name, "MCX", now.date()), now.date(), desk.roll_days_before_expiry)
        if exp is None:
            return None
        return Tradable(name, futures_symbol(name, exp), "MCX", "options", spec.multiplier, spec.group, exp)
    if desk.instrument == "options":
        # The desk scans the underlying (an index or a stock); the option contract is picked when a signal fires.
        idx_exchange, _ = exchanges_for(name)
        spec = snap.contracts.get(name.upper())
        if spec is None and is_stock(name):
            # Stock lot sizes change with NSE's periodic revisions: the broker's lot size is used when the option
            # is picked, so no contract spec is needed.
            return Tradable(name, name, idx_exchange, "options", 1.0, option_group(name))
        if spec is None:
            return None
        return Tradable(name, name, idx_exchange, "options", spec.multiplier, spec.group)
    spec = snap.contracts.get(name.upper())
    if spec is None or expiries is None:
        return None  # no contract spec: refuse to trade rather than guess the multiplier
    exp = front_month(expiries.expiries(name, desk.exchange, now.date()), now.date(), desk.roll_days_before_expiry)
    if exp is None:
        return None
    return Tradable(name, futures_symbol(name, exp), desk.exchange, "futures", spec.multiplier, spec.group, exp)


# ------------------------------------------------------------------ options --

_OPT = re.compile(r"^(?P<root>[A-Z]+?)(?P<exp>\d{2}[A-Z]{3}\d{2})(?P<strike>\d+(?:\.\d+)?)(?P<type>CE|PE)$")

#: Delta by strike offset when the broker's Greeks are not available (replays): textbook values near the money.
DEFAULT_DELTA = {"ITM2": 0.70, "ITM1": 0.60, "ATM": 0.50, "OTM1": 0.40, "OTM2": 0.30}


@dataclass(frozen=True)
class OptionContract:
    symbol: str
    exchange: str
    underlying: str
    expiry: date
    strike: float
    option_type: str  # CE | PE
    lot_size: float
    delta: float      # absolute delta


def option_type_for(side: str) -> str:
    return "CE" if side == "BUY" else "PE"


def offset_steps(offset: str, option_type: str) -> int:
    """Strike steps away from ATM: ITM is below spot for calls and above for puts."""
    n = 0 if offset == "ATM" else int(offset[-1])
    itm = offset.startswith("ITM")
    if option_type == "CE":
        return -n if itm else n
    return n if itm else -n


def pick_expiry(expiries: list[date], today: date, min_days: int) -> date | None:
    for exp in sorted(expiries):
        if (exp - today).days >= min_days:
            return exp
    return None


class OptionPicker(Protocol):
    def pick(self, underlying: str, side: str, spot: float, now: datetime, desk: DeskConfig) -> OptionContract | None: ...


class LiveOptionPicker:
    """OpenAlgo: expiries, the strike at the desk's offset (optionsymbol, with the broker's lot size), and delta."""

    def __init__(self, client: OpenAlgoReadClient):
        self.client = client
        self._expiries: dict[tuple[str, date], list[date]] = {}

    def pick(self, underlying, side, spot, now, desk):
        idx_exchange, opt_exchange = exchanges_for(underlying)
        key = (underlying, now.date())
        if key not in self._expiries:
            rows = self.client.call("expiry", {"symbol": underlying, "exchange": opt_exchange,
                                               "instrumenttype": "options"}) or []
            self._expiries[key] = sorted(expiry_date(r) for r in rows)
        exp = pick_expiry(self._expiries[key], now.date(), desk.option_min_days_to_expiry)
        if exp is None:
            return None
        otype = option_type_for(side)
        res = self.client.call("optionsymbol", {
            "underlying": underlying, "exchange": idx_exchange, "expiry_date": exp.strftime("%d%b%y").upper(),
            "offset": desk.option_offset, "option_type": otype,
        })
        symbol = res.get("symbol") if isinstance(res, dict) else None
        if not symbol:
            return None
        m = _OPT.match(symbol)
        delta = DEFAULT_DELTA[desk.option_offset]
        try:
            g = self.client.call("optiongreeks", {"symbol": symbol, "exchange": opt_exchange,
                                                  "underlying_symbol": underlying,
                                                  "underlying_exchange": idx_exchange})
            delta = abs(float((g.get("greeks") or {}).get("delta"))) or delta
        except Exception:  # Greeks are a refinement; the offset default is a safe fallback
            pass
        return OptionContract(symbol, opt_exchange, underlying, exp, float(m.group("strike")) if m else 0.0, otype,
                              float(res.get("lotsize") or 1), delta)


class RecordedOptionPicker:
    """Contracts the recorder stored (replays). Strike step and expiries come from the recorded symbols."""

    def __init__(self, engine: Engine, lot_sizes: dict[str, float]):
        self.engine = engine
        self.lot_sizes = lot_sizes
        self._chains: dict[str, dict[tuple[date, str], list[float]]] = {}

    def _chain(self, underlying: str) -> dict[tuple[date, str], list[float]]:
        if underlying not in self._chains:
            _, opt_exchange = exchanges_for(underlying)
            symbols = CandleStore(self.engine).symbols(opt_exchange, underlying)
            chain: dict[tuple[date, str], list[float]] = {}
            for sym in symbols:
                m = _OPT.match(sym)
                if m and m.group("root") == underlying:
                    chain.setdefault((expiry_date(m.group("exp")), m.group("type")), []).append(float(m.group("strike")))
            self._chains[underlying] = {k: sorted(v) for k, v in chain.items()}
        return self._chains[underlying]

    def pick(self, underlying, side, spot, now, desk):
        _, opt_exchange = exchanges_for(underlying)
        otype = option_type_for(side)
        chain = self._chain(underlying)
        exp = pick_expiry([e for e, t in chain if t == otype], now.date(), desk.option_min_days_to_expiry)
        if exp is None:
            return None
        strikes = chain[(exp, otype)]
        atm = min(strikes, key=lambda k: abs(k - spot))
        step = min((b - a for a, b in zip(strikes, strikes[1:]) if b > a), default=0) or 1
        target = atm + offset_steps(desk.option_offset, otype) * step
        strike = min(strikes, key=lambda k: abs(k - target))
        if abs(strike - target) > step / 2:
            return None  # the wanted strike was not recorded
        k = int(strike) if strike == int(strike) else strike
        symbol = f"{underlying}{exp.strftime('%d%b%y').upper()}{k}{otype}"
        return OptionContract(symbol, opt_exchange, underlying, exp, strike, otype,
                              self.lot_sizes.get(underlying.upper(), 1.0), DEFAULT_DELTA[desk.option_offset])


class StaticOptionPicker:
    """Fixed answer (tests)."""

    def __init__(self, contract: OptionContract | None):
        self.contract = contract

    def pick(self, underlying, side, spot, now, desk):
        return self.contract
