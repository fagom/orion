"""Download expired-option minute data for a given list of days (expiry days and the day before).
    uv run python research/oa_expired/download_days.py PLAN.json
PLAN: [{"und": "BANKNIFTY", "seg": "NSE_FNO", "sec": "25", "inst": "OPTIDX", "flag": "WEEK", "code": 1, "width": 5,
        "days": ["2024-06-04", ...]}, ...]   (sec optional: resolved by OpenAlgo from `und`)
Saves .orion/expired/{und}_{flag}{code}/{from}_{off}_{C|P}.parquet; consecutive days are paired into one request.
"""
import json, os, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import pandas as pd
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))
from orion.data.openalgo_client import OpenAlgoError, OpenAlgoReadClient

ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
FIELDS = ["open", "high", "low", "close", "iv", "volume", "strike", "oi", "spot"]
local = threading.local()

def client():
    if not hasattr(local, "c"):
        local.c = OpenAlgoReadClient()
    return local.c

def fetch(job):
    s, d0, off, side, path = job
    p = {"exchangeSegment": s["seg"], "interval": 1, "instrument": s["inst"], "expiryFlag": s["flag"], "expiryCode": s["code"],
         "strike": "ATM" if off == 0 else f"ATM{off:+d}", "drvOptionType": side, "requiredData": FIELDS,
         "fromDate": d0.isoformat(), "toDate": (d0 + timedelta(days=1)).isoformat()}
    body = {"params": dict(p, securityId=s["sec"])} if s.get("sec") else {"params": p, "underlying": s["und"], "underlying_exchange": s.get("und_ex", "NSE")}
    for attempt in range(6):
        try:
            d = client().call("expiredhistory", body)
            leg = (d or {}).get("ce" if side == "CALL" else "pe") or {}
            df = pd.DataFrame({k: leg.get(k) or [] for k in FIELDS + ["timestamp"]})
            df["off"] = off; df["side"] = "CE" if side == "CALL" else "PE"
            df.to_parquet(path); return len(df)
        except OpenAlgoError as e:
            if "DH-905" in str(e):
                pd.DataFrame().to_parquet(path); return 0
            if "not found" in str(e):
                return -1
            time.sleep(3 * (attempt + 1))
        except Exception:
            time.sleep(3 * (attempt + 1))
    return -1

def main():
    plan = json.load(open(sys.argv[1]))
    jobs = []
    for s in plan:
        out = ROOT + f"expired/{s['und']}_{s['flag']}{s['code']}/"
        os.makedirs(out, exist_ok=True)
        days = sorted(date.fromisoformat(x) for x in set(s["days"]))
        starts, i = [], 0
        while i < len(days):
            starts.append(days[i])
            i += 2 if i + 1 < len(days) and days[i + 1] == days[i] + timedelta(days=1) else 1
        for d0 in starts:
            for off in range(-s["width"], s["width"] + 1):
                for side in ("CALL", "PUT"):
                    path = out + f"{d0.isoformat()}_{off:+d}_{side[0]}.parquet"
                    if not os.path.exists(path):
                        jobs.append((s, d0, off, side, path))
    print(f"{len(jobs)} requests", flush=True)
    t0, done, bars, fails = time.time(), 0, 0, 0
    with ThreadPoolExecutor(3) as ex:
        for n in ex.map(fetch, jobs):
            done += 1; bars += max(n, 0); fails += n < 0
            if done % 500 == 0:
                rate = done / (time.time() - t0)
                print(f"{done}/{len(jobs)} {rate:.1f}/s bars {bars} fails {fails} eta {(len(jobs)-done)/rate/60:.0f} min", flush=True)
    print(f"done: {done} requests, {bars} bars, {fails} failed", flush=True)

if __name__ == "__main__":
    main()
