"""Per-day minute panels from the downloaded rolling-strike files: fixed-strike option bars + the spot path."""
import glob, os
from collections import defaultdict
import numpy as np, pandas as pd
ROOT = os.path.join(os.path.dirname(__file__), "../../../../.orion/")

def load_series(name="NIFTY_WEEK1"):
    files = sorted(glob.glob(ROOT + f"expired/{name}/*.parquet"))
    by_start = defaultdict(list)
    for f in files:
        by_start[os.path.basename(f)[:10]].append(f)
    return by_start

def day_frames(name="NIFTY_WEEK1"):
    """Yields (date, spot Series indexed by minute, option bars DataFrame indexed by (t, strike, side))."""
    cache = ROOT + f"expired/{name}_days.parquet"
    if os.path.exists(cache):
        allx = pd.read_parquet(cache)
    else:
        parts = []
        for start, fs in sorted(load_series(name).items()):
            xs = [pd.read_parquet(f) for f in fs]
            xs = [x for x in xs if len(x)]
            if xs:
                parts.append(pd.concat(xs, ignore_index=True))
        allx = pd.concat(parts, ignore_index=True)
        allx["t"] = pd.to_datetime(allx.timestamp, unit="s") + pd.Timedelta(hours=5, minutes=30)
        allx = allx[(allx.t.dt.time >= pd.Timestamp("09:15").time()) & (allx.t.dt.time <= pd.Timestamp("15:30").time())]
        allx = allx.drop_duplicates(["t", "strike", "side"]).drop(columns=["timestamp"])
        allx.to_parquet(cache)
    for d, x in allx.groupby(allx.t.dt.date):
        spot = x.groupby("t").spot.median().sort_index()
        bars = x.set_index(["t", "strike", "side"])[["open", "high", "low", "close", "iv", "volume", "oi"]].sort_index()
        yield d, spot, bars
