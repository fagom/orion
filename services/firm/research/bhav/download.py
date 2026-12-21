"""Download NSE F&O daily bhavcopies (public archive) and keep a compact options + futures table per day.

    uv run python research/bhav/download.py 2022-01-01 2026-12-18

Polite: one request per second, skips days already saved; holidays simply 404.
Output: .orion/bhav/YYYY-MM-DD.parquet with columns
  date, sym, inst (OPT/FUT), idx (bool), expiry, strike, cp (CE/PE/""), open, high, low, close, settle,
  oi, doi, vol, und (underlying price where the file gives it; else NaN)
Kept: futures, and options expiring within 70 days with strikes within +/-20% of the near future.
"""
import io, os, sys, time, zipfile
from datetime import date, timedelta
import httpx, pandas as pd

OUT = os.path.join(os.path.dirname(__file__), "../../../../.orion/bhav")
NEW_FROM = date(2024, 7, 8)
UA = {"User-Agent": "Mozilla/5.0"}

def urls(d):
    new = f"https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
    mon = d.strftime("%b").upper()
    old = f"https://nsearchives.nseindia.com/content/historical/DERIVATIVES/{d.year}/{mon}/fo{d:%d}{mon}{d.year}bhav.csv.zip"
    return [new, old] if d >= NEW_FROM else [old, new]

def parse(raw: bytes, d: date) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        x = pd.read_csv(z.open(z.namelist()[0]))
    x.columns = [c.strip() for c in x.columns]
    if "TckrSymb" in x.columns:  # UDiFF format (from July 2024)
        tp = x.FinInstrmTp.str.strip()
        x = x[tp.isin(["IDO", "STO", "IDF", "STF"])]
        tp = x.FinInstrmTp.str.strip()
        o = pd.DataFrame({"sym": x.TckrSymb.str.strip(), "inst": tp.str[2].map({"O": "OPT", "F": "FUT"}),
                          "idx": tp.str[0] == "I", "expiry": pd.to_datetime(x.XpryDt).dt.date,
                          "strike": x.StrkPric.fillna(0).astype(float), "cp": x.OptnTp.fillna("").str.strip(),
                          "open": x.OpnPric, "high": x.HghPric, "low": x.LwPric, "close": x.ClsPric,
                          "settle": x.SttlmPric, "oi": x.OpnIntrst, "doi": x.ChngInOpnIntrst,
                          "vol": x.TtlTradgVol, "und": x.UndrlygPric})
    else:
        ins = x.INSTRUMENT.str.strip()
        x = x[ins.isin(["OPTIDX", "OPTSTK", "FUTIDX", "FUTSTK"])]
        ins = x.INSTRUMENT.str.strip()
        o = pd.DataFrame({"sym": x.SYMBOL.str.strip(), "inst": ins.str[:3], "idx": ins.str[3:] == "IDX",
                          "expiry": pd.to_datetime(x.EXPIRY_DT.str.strip(), format="%d-%b-%Y").dt.date,
                          "strike": x.STRIKE_PR.astype(float), "cp": x.OPTION_TYP.str.strip().replace("XX", ""),
                          "open": x.OPEN, "high": x.HIGH, "low": x.LOW, "close": x.CLOSE, "settle": x.SETTLE_PR,
                          "oi": x.OPEN_INT, "doi": x.CHG_IN_OI, "vol": x.CONTRACTS, "und": float("nan")})
    o.insert(0, "date", d)
    fut = o[o.inst == "FUT"].sort_values("expiry").groupby("sym").close.first()
    opt = o[o.inst == "OPT"]
    ref = opt.sym.map(fut)
    keep = (opt.expiry <= d + timedelta(70)) & ((opt.strike / ref - 1).abs() <= 0.20)
    return pd.concat([o[o.inst == "FUT"], opt[keep.fillna(False)]], ignore_index=True)

def main():
    a, b = date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[2])
    os.makedirs(OUT, exist_ok=True)
    got = miss = 0
    with httpx.Client(headers=UA, timeout=30, follow_redirects=True) as c:
        d = a
        while d <= b:
            path = os.path.join(OUT, f"{d}.parquet")
            if d.weekday() < 5 and not os.path.exists(path):
                ok = False
                for u in urls(d):
                    try:
                        r = c.get(u)
                    except httpx.HTTPError:
                        time.sleep(5); continue
                    time.sleep(1.0)
                    if r.status_code == 200 and r.content[:2] == b"PK":
                        parse(r.content, d).to_parquet(path); ok = True; break
                got += ok; miss += not ok
                if (got + miss) % 50 == 0:
                    print(f"{d}: saved {got}, missing {miss}", flush=True)
            d += timedelta(1)
    print(f"done: saved {got}, missing (holidays/unavailable) {miss}")

if __name__ == "__main__":
    main()
