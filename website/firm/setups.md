# Setups and exits

## Setups

Defined in `services/firm/orion/quant/setups.py`, zones in `quant/zones.py`.

| Setup | Idea |
|---|---|
| EMA pullback | Trend continuation: enter on a pullback to the fast EMA in a trending regime |
| Opening-range breakout | Trade the first close outside the opening range |
| Liquidity sweep | Price runs a stop pool (previous-day high/low, equal highs/lows, swing points) and closes back inside |
| Supply/demand zone | First return to a fresh base that launched an impulsive move |
| Fair value gap | First retrace into a three-candle imbalance left by displacement |

Structure setups place the stop beyond the structure, with ATR buffers and caps, and target the next untouched
liquidity level, falling back to a fixed R multiple.

Each candidate is scored as setup quality × market regime × higher-timeframe alignment, and only scores above
the desk's threshold go on to review.

## Exits

Set per desk in `firm/exits.py`:

- fixed stop and target
- breakeven at *x*R
- partial booking at *x*R
- an ATR trailing stop from *x*R
- a time stop (close if not at *y*R after *n* bars)
- the session square-off

R is always measured from the initial stop.

::: tip What has held up so far
Only **EMA pullback** has held up out of sample: on 5m index options with the trailing exit, and on 15m MCX
with a breakeven at 1R, then a trailing stop (both halves positive). The other setups lost in research and stay disabled. Samples are small; re-run the
[research](/firm/research) as more sessions are recorded.
:::
