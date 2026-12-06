"""OHLCV bars: parsing OpenAlgo history, completed-bar filtering, Postgres cache.

Bars are pandas DataFrames indexed by bar *start* time (tz-aware, IST) with
columns open, high, low, close, volume.
"""

from __future__ import annotations

import os
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import Engine, text

IST = ZoneInfo("Asia/Kolkata")
COLUMNS = ["open", "high", "low", "close", "volume"]

INTERVAL_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "D": 375}


def interval_delta(interval: str) -> timedelta:
    if interval == "D":
        return timedelta(days=1)
    return timedelta(minutes=INTERVAL_MINUTES[interval])


def empty_bars() -> pd.DataFrame:
    return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([], tz=IST, name="ts"), dtype=float)


def parse_history(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """OpenAlgo /history rows -> bars. Accepts ISO strings or epoch seconds for `timestamp`."""
    if not rows:
        return empty_bars()
    df = pd.DataFrame(rows)
    ts = df["timestamp"]
    if pd.api.types.is_numeric_dtype(ts):
        index = pd.to_datetime(ts, unit="s", utc=True)
    else:
        index = pd.to_datetime(ts, utc=True)
    df.index = pd.DatetimeIndex(index).tz_convert(IST).rename("ts")
    df = df[COLUMNS].astype(float)
    return df[~df.index.duplicated(keep="last")].sort_index()


def completed(bars: pd.DataFrame, interval: str, now: datetime) -> pd.DataFrame:
    """Drop the still-forming bar: keep bars whose end time is at or before `now`."""
    if bars.empty:
        return bars
    return bars[bars.index + interval_delta(interval) <= now]


def session(bars: pd.DataFrame, day: date) -> pd.DataFrame:
    return bars[bars.index.date == day]


def resample(bars: pd.DataFrame, interval: str, session_open: str = "09:15") -> pd.DataFrame:
    """Build `interval` bars from finer ones, with buckets anchored at the session open
    (NSE hourly bars start 09:15, MCX at 09:00), as brokers align them."""
    if bars.empty or interval == "D":
        if interval == "D" and not bars.empty:
            g = bars.groupby(bars.index.date)
            out = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                                "close": g["close"].last(), "volume": g["volume"].sum()})
            out.index = pd.DatetimeIndex([pd.Timestamp(d, tz=IST) for d in out.index], name="ts")
            return out
        return bars
    minutes = INTERVAL_MINUTES[interval]
    h, m = (int(x) for x in session_open.split(":"))
    offset = pd.Timedelta(minutes=(h * 60 + m) % minutes)
    out = bars.resample(f"{minutes}min", label="left", closed="left", origin="start_day", offset=offset).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    return out.dropna(subset=["open"])


class CandleStore:
    """Recorded OHLCV bars. `CandleStore(engine)` gives the Parquet store when `ORION_CANDLES_DIR` is set
    (production: compressed files on local disk), otherwise the Postgres `candles` table."""

    def __new__(cls, engine: Engine | None = None, root: str | None = None):
        if cls is CandleStore:
            if root is None:
                from orion.settings import get_settings
                root = get_settings().candles_dir or None
            cls = ParquetCandleStore if root else DbCandleStore
        return object.__new__(cls)

    def load(self, symbol: str, exchange: str, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        raise NotImplementedError

    def symbols(self, exchange: str, prefix: str = "", suffix: str = "") -> list[str]:
        raise NotImplementedError

    def load_or_resample(self, symbol: str, exchange: str, interval: str, start: datetime, end: datetime,
                         session_open: str = "09:15") -> pd.DataFrame:
        """Recorded bars for `interval`, or ones resampled from the finest recorded interval below it."""
        bars = self.load(symbol, exchange, interval, start, end)
        target = INTERVAL_MINUTES[interval]
        for finer in ("5m", "1m"):
            if INTERVAL_MINUTES[finer] < target:
                base = self.load(symbol, exchange, finer, start, end)
                if base.empty:
                    continue
                # Stored bars of this interval can be a stale partial copy (an older fetch): when the finer
                # recording reaches further back or forward, resample it rather than lose those sessions.
                step = pd.Timedelta(minutes=target)
                if bars.empty or base.index[0] < bars.index[0] - step or base.index[-1] >= bars.index[-1] + step:
                    return resample(base, interval, session_open)
                return bars
        return bars


class DbCandleStore(CandleStore):
    def __init__(self, engine: Engine | None = None, root: str | None = None):
        self.engine = engine

    def upsert(self, symbol: str, exchange: str, interval: str, bars: pd.DataFrame) -> int:
        if bars.empty:
            return 0
        rows = [
            {"symbol": symbol, "exchange": exchange, "interval": interval, "ts": ts.to_pydatetime(),
             "open": r.open, "high": r.high, "low": r.low, "close": r.close, "volume": int(r.volume)}
            for ts, r in bars.iterrows()
        ]
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    insert into candles (symbol, exchange, interval, ts, open, high, low, close, volume)
                    values (:symbol, :exchange, :interval, :ts, :open, :high, :low, :close, :volume)
                    on conflict (symbol, exchange, interval, ts) do update set
                      open = excluded.open, high = excluded.high, low = excluded.low,
                      close = excluded.close, volume = excluded.volume
                    """
                ),
                rows,
            )
        return len(rows)

    def last_ts(self, symbol: str, exchange: str, interval: str) -> datetime | None:
        with self.engine.connect() as conn:
            return conn.execute(
                text("select max(ts) from candles where symbol = :s and exchange = :e and interval = :i"),
                {"s": symbol, "e": exchange, "i": interval},
            ).scalar_one()

    def load(self, symbol: str, exchange: str, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    select ts, open, high, low, close, volume from candles
                    where symbol = :s and exchange = :e and interval = :i and ts >= :start and ts < :end
                    order by ts
                    """
                ),
                {"s": symbol, "e": exchange, "i": interval, "start": start, "end": end},
            ).all()
        if not rows:
            return empty_bars()
        df = pd.DataFrame(rows, columns=["ts", *COLUMNS]).set_index("ts")
        df.index = pd.DatetimeIndex(df.index).tz_convert(IST)
        return df.astype(float)

    def symbols(self, exchange: str, prefix: str = "", suffix: str = "") -> list[str]:
        with self.engine.connect() as conn:
            return list(conn.execute(text("select distinct symbol from candles where exchange = :e and symbol like :p"),
                                     {"e": exchange, "p": f"{prefix}%{suffix}"}).scalars().all())


class ParquetCandleStore(CandleStore):
    """One zstd Parquet file per symbol and month: <root>/<exchange>/<interval>/<symbol>/<YYYY-MM>.parquet.
    Writes are atomic (temp file + rename) and serialized in-process."""

    _lock = threading.RLock()

    def __init__(self, engine: Engine | None = None, root: str | None = None):
        if root is None:
            from orion.settings import get_settings
            root = get_settings().candles_dir
        self.root = Path(root)

    def _dir(self, symbol: str, exchange: str, interval: str) -> Path:
        return self.root / exchange / interval / symbol.replace("/", "_")

    @staticmethod
    def _read(path: Path) -> pd.DataFrame:
        df = pd.read_parquet(path)
        df.index = pd.DatetimeIndex(df.index).tz_convert(IST)
        return df

    def upsert(self, symbol: str, exchange: str, interval: str, bars: pd.DataFrame) -> int:
        if bars.empty:
            return 0
        bars = bars[COLUMNS].astype({"open": "float64", "high": "float64", "low": "float64", "close": "float64",
                                     "volume": "int64"})
        bars.index = pd.DatetimeIndex(bars.index).tz_convert(IST)
        bars.index.name = "ts"
        d = self._dir(symbol, exchange, interval)
        with self._lock:
            d.mkdir(parents=True, exist_ok=True)
            for month, part in bars.groupby(bars.index.strftime("%Y-%m")):
                path = d / f"{month}.parquet"
                if path.exists():
                    old = self._read(path)
                    part = pd.concat([old[~old.index.isin(part.index)], part])
                part = part.sort_index()
                tmp = path.with_suffix(".tmp")
                part.to_parquet(tmp, compression="zstd")
                os.replace(tmp, path)
        return len(bars)

    def _months(self, symbol: str, exchange: str, interval: str) -> list[Path]:
        d = self._dir(symbol, exchange, interval)
        return sorted(d.glob("*.parquet")) if d.exists() else []

    def last_ts(self, symbol: str, exchange: str, interval: str) -> datetime | None:
        files = self._months(symbol, exchange, interval)
        if not files:
            return None
        df = self._read(files[-1])
        return df.index.max().to_pydatetime() if not df.empty else None

    def load(self, symbol: str, exchange: str, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        lo = pd.Timestamp(start).tz_convert(IST).strftime("%Y-%m")
        hi = pd.Timestamp(end).tz_convert(IST).strftime("%Y-%m")
        parts = [self._read(f) for f in self._months(symbol, exchange, interval) if lo <= f.stem <= hi]
        if not parts:
            return empty_bars()
        df = pd.concat(parts).sort_index()
        df = df[(df.index >= start) & (df.index < end)]
        return df[COLUMNS].astype(float) if not df.empty else empty_bars()

    def symbols(self, exchange: str, prefix: str = "", suffix: str = "") -> list[str]:
        base = self.root / exchange
        if not base.exists():
            return []
        out = {p.name for iv in base.iterdir() if iv.is_dir() for p in iv.iterdir()
               if p.is_dir() and p.name.startswith(prefix) and p.name.endswith(suffix)}
        return sorted(out)
