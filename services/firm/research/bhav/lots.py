"""Lot sizes per (symbol, month) from the first new-format bhavcopy of each month (July 2024 on).
Earlier months use the July 2024 lot (same SEBI contract-size regime until Nov 2024)."""
import os, sys
from datetime import date, timedelta
import pandas as pd
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))
from orion.swing.bhav import BhavStore
ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")
st = BhavStore(ROOT + "bhav_lots")
have = BhavStore(ROOT + "bhav").days()
rows = []
m = date(2024, 7, 1)
while m <= date(2026, 12, 1):
    d = next((x for x in have if x >= m and x.month == m.month and x.year == m.year), None)
    if d and st.fetch(d):
        x = st.load(d)
        x = x[(x.inst == "OPT") & (~x.idx)].groupby("sym").lot.first().reset_index()
        x["month"] = pd.Period(m, "M")
        rows.append(x)
    m = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
out = pd.concat(rows)
out.to_parquet(ROOT + "bhav_lots.parquet")
print(out.groupby("month").size().to_string()); print(out[out.sym.isin(["TCS", "RELIANCE"])].pivot(index="month", columns="sym", values="lot").to_string())
