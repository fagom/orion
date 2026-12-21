"""Download minute history of expired options through OpenAlgo's /expiredhistory endpoint (Dhan rolling data).

    uv run python research/oa_expired/download.py NIFTY WEEK 1 5         # underlying, expiryFlag, expiryCode, +-strikes
Saves .orion/expired/{UNDERLYING}_{FLAG}{CODE}/{from}_{offset}_{side}.parquet (resumable; skips existing).
One request covers fromDate..fromDate+1 calendar day (Dhan's limit), so consecutive sessions are paired.
Trading days come from the NSE bhavcopy files already on disk.
"""
import glob, os, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import pandas as pd
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))
from orion.data.openalgo_client import OpenAlgoError, OpenAlgoReadClient

ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
SEC = {"NIFTY": ("13", "OPTIDX"), "BANKNIFTY": ("25", "OPTIDX"), "FINNIFTY": ("27", "OPTIDX")}
FIELDS = ["open", "high", "low", "close", "iv", "volume", "strike", "oi", "spot"]
local = threading.local()

def client():
    if not hasattr(local, "c"):
        local.c = OpenAlgoReadClient()
    return local.c

def fetch(job):
    und, flag, code, d0, off, side, path = job
    sec, inst = SEC.get(und, (None, "OPTSTK"))
    strike = "ATM" if off == 0 else f"ATM{off:+d}"
    p = {"exchangeSegment": "NSE_FNO", "interval": 1, "instrument": inst, "expiryFlag": flag, "expiryCode": code,
         "strike": strike, "drvOptionType": side, "requiredData": FIELDS,
         "fromDate": d0.isoformat(), "toDate": (d0 + timedelta(days=1)).isoformat()}
    body = {"params": dict(p, securityId=sec)} if sec else {"params": p, "underlying": und, "underlying_exchange": "NSE"}
    for attempt in range(4):
        try:
            d = client().call("expiredhistory", body)
            leg = (d or {}).get("ce" if side == "CALL" else "pe") or {}
            df = pd.DataFrame({k: leg.get(k) or [] for k in FIELDS + ["timestamp"]})
            df["off"] = off; df["side"] = side[0] + "E" if side == "CALL" else "PE"
            df.to_parquet(path)
            return len(df)
        except OpenAlgoError as e:
            msg = str(e)
            if "DH-905" in msg or "No data" in msg:
                pd.DataFrame().to_parquet(path); return 0
            time.sleep(2 * (attempt + 1))
        except Exception:
            time.sleep(2 * (attempt + 1))
    return -1

def main():
    und, flag, code, width = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    start = date.fromisoformat(sys.argv[5]) if len(sys.argv) > 5 else date(2022, 1, 3)
    out = ROOT + f"expired/{und}_{flag}{code}/"
    os.makedirs(out, exist_ok=True)
    days = sorted(date.fromisoformat(os.path.basename(f)[:10]) for f in glob.glob(ROOT + "bhav/*.parquet"))
    days = [d for d in days if d >= start]
    starts, i = [], 0
    while i < len(days):
        starts.append(days[i])
        i += 2 if i + 1 < len(days) and days[i + 1] == days[i] + timedelta(days=1) else 1
    jobs = [(und, flag, code, d0, off, side, out + f"{d0.isoformat()}_{off:+d}_{side[0]}.parquet")
            for d0 in starts for off in range(-width, width + 1) for side in ("CALL", "PUT")]
    jobs = [j for j in jobs if not os.path.exists(j[-1])]
    print(f"{und} {flag}{code}: {len(starts)} requests per series, {len(jobs)} to fetch", flush=True)
    t0, done, bars, fails = time.time(), 0, 0, 0
    with ThreadPoolExecutor(4) as ex:
        for n in ex.map(fetch, jobs):
            done += 1; bars += max(n, 0); fails += n < 0
            if done % 500 == 0:
                rate = done / (time.time() - t0)
                print(f"{done}/{len(jobs)} {rate:.1f}/s bars {bars} fails {fails} eta {(len(jobs)-done)/rate/60:.0f} min", flush=True)
    print(f"done: {done} requests, {bars} bars, {fails} failed", flush=True)

if __name__ == "__main__":
    main()
