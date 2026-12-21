"""MCX Options desk, each setup, on Orion's own recorded MCX futures + option candles (copied from production).

    ORION_CANDLES_DIR=.orion/prod_candles uv run python research/oa_expired/replay_mcx.py SETUP
Production config, Orion's engine, deterministic review, fixed ATM strike from the recorded contracts.
"""
import os, sys
from datetime import date, timedelta
import pandas as pd
sys.path.insert(0, os.path.dirname(__file__)); sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))
import prod_replay as P
from orion.backtest.replay import load_recorded_futures, recorded_options_market, run_session
from orion.firm.market import ReplayMarket
from orion.config.schema import SETUP_KINDS

setup = sys.argv[1]
mode = sys.argv[2] if len(sys.argv) > 2 else "prod"
snap = P.prod_snapshot(None)
if mode == "1lot":  # size every signal at the desk's 1 lot (risk cap lifted)
    import dataclasses; snap = dataclasses.replace(snap, risk=snap.risk.model_copy(update={"risk_per_trade_pct": 100.0}))
setups = list(SETUP_KINDS) if setup == "all" else [setup]
snap.desks["mcx-options"] = snap.desks["mcx-options"].model_copy(update={"setups": setups})
rows, d = [], date(2026, 10, 20)
while d <= date(2026, 12, 18):
    if d.weekday() < 5:
        try:
            opt_market, picker = recorded_options_market(None, snap, "mcx-options", d, 20)
            bars, expiries = load_recorded_futures(None, snap, "mcx-options", d, 20)
            from datetime import datetime, time as dtime
            from orion.data.candles import IST, CandleStore
            cs = CandleStore(None)
            lo = datetime.combine(d - timedelta(days=20), dtime(0), IST); hi = datetime.combine(d + timedelta(days=1), dtime(0), IST)
            loader = lambda sym, iv: cs.load_or_resample(sym, "MCX", iv, lo, hi, session_open="09:00")  # noqa: E731
            market = ReplayMarket(bars, "1m", loader=loader)
            if any(not df.empty and (df.index.date == d).any() for df in bars.values()):
                rep, ledger = run_session(snap, "mcx-options", d, market, None, expiries, picker)
                for t in rep.trades:
                    dec = ledger.decisions.get(t.get("decision_id")) or {}
                    rows.append({k: t.get(k) for k in ("opened_at", "symbol", "underlying", "entry_price", "exit_price",
                                                        "qty", "multiplier", "net_pnl", "exit_reason")} | {"date": d, "setup": dec.get("setup")})
        except Exception as e:
            print(d, "error", str(e)[:150], flush=True)
    d += timedelta(days=1)
out = pd.DataFrame(rows); os.makedirs(P.ROOT + "setups", exist_ok=True)
out.to_parquet(P.ROOT + f"setups/mcx-options_{setup}_{mode}.parquet")
print(f"mcx-options {setup} {mode}: {len(out)} trades, net ₹{out.net_pnl.sum() if len(out) else 0:,.0f}, "
      f"first {out.date.min() if len(out) else '-'}", flush=True)
