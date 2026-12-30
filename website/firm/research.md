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
uv run python -m orion.backtest.research --desk mcx-options --from 2026-10-19 --to 2026-12-01 \
    --timeframes 5m,15m --setups ema_pullback,fvg,liquidity_sweep --exits fixed,be1,trail,time --train 0.5
```

The research table reports trades, net and gross P&L after charges, expectancy, profit factor, win rate and a
t-statistic for both halves.

::: warning Trust only what survives both halves
A variant that is positive in the training half but not the test half is noise. Keep only variants that are
positive in **both**.
:::

## The Strategy Researcher

The Strategy Researcher runs every Saturday at 09:00 (Settings → Strategy research), or from **Team → Research →
Study now**. For each options desk it reads a replay of the earlier recorded sessions, the live paper trades and the
journal's lessons, and proposes up to three changes to entry filters or exits. It cannot touch capital, lots, loss
limits or what is traded.

Each proposal is replayed against the desk as it is today and must:

- have at least 30 trades to judge it on;
- do better in the earlier 60% of sessions, and again in the later 40%;
- make money after charges in the later sessions;
- not deepen the worst losing run by more than a quarter;
- beat the current desk by more than luck would usually explain (t ≥ 1.65 on the per-session difference).

Proposals that pass wait in the Inbox. Approving one saves a new version of the desk, which its version history can
undo; nothing is ever applied on its own. Replays buy the at-the-money strike and run no agent reviews, so they
compare the rules, not the exact live result. The samples are small: treat a pass as evidence, not proof.
