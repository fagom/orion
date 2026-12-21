"""Fetch real 1m index bars through OpenAlgo /history into .orion/idx1m_{SYM}.parquet (weekly chunks, resumable)."""
import os, sys
from datetime import date, timedelta
import pandas as pd
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))
from orion.data.candles import parse_history
from orion.data.openalgo_client import OpenAlgoReadClient
ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
sym, exch = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "NSE_INDEX"
START = date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else date(2021, 11, 1)
out = ROOT + f"idx1m_{sym}.parquet"
c = OpenAlgoReadClient(); parts = []
d = START
while d < date(2026, 12, 19):
    e = min(d + timedelta(days=6), date(2026, 12, 18))
    for _ in range(4):
        try:
            parts.append(parse_history(c.history(sym, exch, "1m", d.isoformat(), e.isoformat()))); break
        except Exception as ex:
            print("retry", d, str(ex)[:80], flush=True)
    d = e + timedelta(days=1)
df = pd.concat(parts); df = df[~df.index.duplicated()].sort_index()
df = df[(df.index.time >= pd.Timestamp("09:15").time()) & (df.index.time <= pd.Timestamp("15:29").time())]
df.to_parquet(out); print(sym, len(df), df.index.min(), df.index.max())
