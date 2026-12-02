# Research and backtesting

All research runs on recorded data, filling on 1-minute bars and scanning at bar boundaries, just like live
trading.

## Replay a session through the real engine

Deterministic and free, or with real agents (billed).

```sh
cd services/firm
uv run python -m orion.backtest.replay --desk index-options --date 2026-11-28
uv run python -m orion.backtest.replay --desk index-options --from 2026-11-11 --to 2026-12-01 --agents
```

## Strategy research

Setups × timeframes × exits, with a train/test split by date:

```sh
uv run python -m orion.backtest.research --desk mcx-futures --from 2026-10-19 --to 2026-12-01 \
    --timeframes 5m,15m --setups ema_pullback,fvg,liquidity_sweep --exits fixed,be1,trail,time --train 0.5
```

The research table reports trades, net and gross P&L after charges, expectancy, profit factor, win rate and a
t-statistic for both halves.

::: warning Trust only what survives both halves
A variant that is positive in the training half but not the test half is noise. Keep only variants that are
positive in **both**.
:::
