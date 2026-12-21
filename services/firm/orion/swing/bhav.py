"""NSE F&O daily bhavcopy: the public end-of-day file with every futures and options contract.

The post-results desk reads real option prices from it (ATM implied volatility, open interest) once a day.
Files are fetched politely (one request a second), parsed to a compact table and kept on local disk, one
Parquet file per trading day.
"""

from __future__ import annotations

import io
import logging
import os
import time as _time
import zipfile
from datetime import date, timedelta
from pathlib import Path

import httpx
import pandas as pd

log = logging.getLogger("orion.swing.bhav")

#: NSE switched to the UDiFF file format on this date.
NEW_FORMAT_FROM = date(2024, 7, 8)
HEADERS = {"User-Agent": "Mozilla/5.0"}
COLUMNS = ["date", "sym", "inst", "idx", "expiry", "strike", "cp", "open", "high", "low", "close", "settle",
           "oi", "doi", "vol", "lot"]


def urls(d: date) -> list[str]:
    new = f"https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
    mon = d.strftime("%b").upper()
    old = (f"https://nsearchives.nseindia.com/content/historical/DERIVATIVES/{d.year}/{mon}/"
           f"fo{d:%d}{mon}{d.year}bhav.csv.zip")
    return [new, old] if d >= NEW_FORMAT_FROM else [old, new]


def parse(raw: bytes, d: date, max_dte: int = 70, band: float = 0.20) -> pd.DataFrame:
    """Futures, and options expiring within `max_dte` days with strikes within `band` of the near future."""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        x = pd.read_csv(z.open(z.namelist()[0]))
    x.columns = [c.strip() for c in x.columns]
    if "TckrSymb" in x.columns:  # UDiFF
        tp = x.FinInstrmTp.astype(str).str.strip()
        x = x[tp.isin(["IDO", "STO", "IDF", "STF"])].copy()
        tp = x.FinInstrmTp.astype(str).str.strip()
        lot = x["NewBrdLotQty"] if "NewBrdLotQty" in x.columns else pd.Series(float("nan"), index=x.index)
        o = pd.DataFrame({
            "sym": x.TckrSymb.astype(str).str.strip(), "inst": tp.str[2].map({"O": "OPT", "F": "FUT"}),
            "idx": tp.str[0] == "I", "expiry": pd.to_datetime(x.XpryDt).dt.date,
            "strike": pd.to_numeric(x.StrkPric, errors="coerce").fillna(0.0),
            "cp": x.OptnTp.fillna("").astype(str).str.strip(),
            "open": x.OpnPric, "high": x.HghPric, "low": x.LwPric, "close": x.ClsPric, "settle": x.SttlmPric,
            "oi": x.OpnIntrst, "doi": x.ChngInOpnIntrst, "vol": x.TtlTradgVol, "lot": lot,
        })
    else:  # the older format
        ins = x.INSTRUMENT.astype(str).str.strip()
        x = x[ins.isin(["OPTIDX", "OPTSTK", "FUTIDX", "FUTSTK"])].copy()
        ins = x.INSTRUMENT.astype(str).str.strip()
        o = pd.DataFrame({
            "sym": x.SYMBOL.astype(str).str.strip(), "inst": ins.str[:3], "idx": ins.str[3:] == "IDX",
            "expiry": pd.to_datetime(x.EXPIRY_DT.astype(str).str.strip(), format="%d-%b-%Y").dt.date,
            "strike": x.STRIKE_PR.astype(float), "cp": x.OPTION_TYP.astype(str).str.strip().replace("XX", ""),
            "open": x.OPEN, "high": x.HIGH, "low": x.LOW, "close": x.CLOSE, "settle": x.SETTLE_PR,
            "oi": x.OPEN_INT, "doi": x.CHG_IN_OI, "vol": x.CONTRACTS, "lot": float("nan"),
        })
    o.insert(0, "date", d)
    fut = o[o.inst == "FUT"].sort_values("expiry").groupby("sym").close.first()
    opt = o[o.inst == "OPT"]
    ref = opt.sym.map(fut)
    keep = (opt.expiry <= d + timedelta(max_dte)) & ((opt.strike / ref - 1).abs() <= band)
    out = pd.concat([o[o.inst == "FUT"], opt[keep.fillna(False)]], ignore_index=True)
    return out[COLUMNS]


def default_root() -> Path:
    from orion.settings import get_settings
    candles = get_settings().candles_dir
    return (Path(candles).parent / "bhav") if candles else Path(".orion/bhav")


class BhavStore:
    """Daily bhavcopies on disk: `root/YYYY-MM-DD.parquet`."""

    def __init__(self, root: str | os.PathLike | None = None, client: httpx.Client | None = None,
                 pause_s: float = 1.0):
        self.root = Path(root) if root else default_root()
        self._client = client
        self.pause_s = pause_s

    def path(self, d: date) -> Path:
        return self.root / f"{d.isoformat()}.parquet"

    def has(self, d: date) -> bool:
        return self.path(d).exists()

    def fetch(self, d: date) -> bool:
        """Download and save one day. False when NSE has no file for it (holiday, or not published yet)."""
        if self.has(d):
            return True
        self.root.mkdir(parents=True, exist_ok=True)
        own = self._client is None
        c = self._client or httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True)
        try:
            for u in urls(d):
                try:
                    r = c.get(u)
                except httpx.HTTPError as e:
                    log.warning("bhavcopy %s: %s", d, e)
                    continue
                finally:
                    if self.pause_s:
                        _time.sleep(self.pause_s)
                if r.status_code == 200 and r.content[:2] == b"PK":
                    df = parse(r.content, d)
                    tmp = self.path(d).with_suffix(".tmp")
                    df.to_parquet(tmp)
                    tmp.replace(self.path(d))
                    return True
            return False
        finally:
            if own:
                c.close()

    def backfill(self, end: date, sessions: int) -> int:
        """Make sure about `sessions` trading days up to `end` are on disk. Returns the number of new files."""
        got, d, have = 0, end, 0
        tried = 0
        while have < sessions and tried < sessions * 2 + 20:
            if d.weekday() < 5:
                tried += 1
                if self.has(d):
                    have += 1
                elif self.fetch(d):
                    have += 1
                    got += 1
            d -= timedelta(days=1)
        return got

    def days(self) -> list[date]:
        if not self.root.exists():
            return []
        return sorted(date.fromisoformat(p.stem) for p in self.root.glob("*.parquet"))

    def load(self, d: date) -> pd.DataFrame:
        return pd.read_parquet(self.path(d))

    def atm(self, d: date, min_dte: int) -> pd.DataFrame:
        """`signals.atm_rows` for one day, cached next to the bhavcopies."""
        from orion.swing.signals import atm_rows
        p = self.root / f"atm{min_dte}" / f"{d.isoformat()}.parquet"
        if p.exists():
            return pd.read_parquet(p)
        rows = atm_rows(self.load(d), min_dte)
        p.parent.mkdir(parents=True, exist_ok=True)
        rows.to_parquet(p)
        return rows
