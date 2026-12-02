# Options & the Strategist

The options desks trade the **underlying's** signal (the index, or on MCX the front-month future that the
commodity's options are written on) and buy **one lot** of an option: a call on a long signal, a put on a short
one. Which option is decided per signal, in three steps.

## 1. Chain analysis (deterministic)

`services/firm/orion/firm/option_chain.py` reads the option chain with Greeks from OpenAlgo for the nearest
allowed expiry and the next one. On MCX it reads the **mini** contract too (CRUDEOILM, NATURALGASM). For each
strike from ITM2 to OTM3 it computes:

| Metric | How |
|---|---|
| Cost per lot | ask (or LTP) × contract multiplier |
| Spread % | (ask − bid) / LTP |
| Decay | theta as **% of the premium per day** |
| Gain at target | \|Δ\| × move + ½ Γ × move² |
| Risk | min(\|Δ\| × adverse move, premium × premium-stop cap) + one session of theta |
| Premium reward/risk | (gain − decay) / risk |
| Also shown | volume, OI, IV, delta, gamma, vega, days to expiry, expected premium if the target is hit |

**Hard filters** drop what should never be bought, each with its reason, which the agent also sees:

| Filter | Default |
|---|---|
| Max bid/ask spread | 1.5% |
| Min volume / open interest | 100 / 50 |
| Max decay | 6% of premium per day |
| Premium cap | 1 lot must fit within 10% of desk capital |
| Expected value | decay must not exceed the expected gain |

## Chain context (the whole chain)

Alongside the per-strike table, Orion reads the **nearest expiry** (where most open interest sits, 15 strikes each
side) and summarises what the whole chain says about the trade (`firm/chain_context.py`):

| Fact | Meaning |
|---|---|
| OI walls | Strikes with the most call OI (resistance) and put OI (support) |
| Wall ahead / behind | The nearest heavy wall (≥ 60% of the side's max OI) in the trade's direction and behind it, in R from the entry |
| Target beyond the wall | Whether the signal's target sits past the wall ahead |
| PCR | Put/call open interest, and its change since the first snapshot today |
| ATM OI change today | Calls and puts written or closed at the money since the morning |
| Max pain | The expiry price where option buyers collectively lose the most |
| ATM IV, IV rank, skew | Implied volatility now, its percentile over the last 10 days (needs 5+ days of snapshots), and OTM put IV minus OTM call IV |

The context goes to the Options Strategist and the desk analyst as facts, and is stored on every options
decision. It does **not** filter trades yet: whether, say, "skip when the target lies beyond the call wall" helps
is measured first, with

```sh
uv run python -m orion.backtest.chain_study --from 2026-12-02
```

which groups closed options trades by each context fact, split into two halves of the period. A filter is
switched on only once a bucket has enough trades and the same sign in both halves.

## 2. The Options Strategist (agent)

The strategist reads the signal and the filtered table, weighs delta against decay, IV against the expected
move, and liquidity, then returns `buy` with one eligible symbol, or `skip` with reasons.

- A **skip** is recorded as a vetoed decision, so you can see why nothing was bought.
- If the strategist is off, out of budget, or answers with something unusable, a **rule** picks the best
  eligible row by reward/risk with a small decay penalty, preferring the mini when the desk says so.
- Each setup and direction is acted on (bought or skipped) **once per underlying per day**, which also bounds
  the strategist's cost to a few calls a day.

::: details Example from a live session (CRUDEOIL, long signal)
Full CRUDEOIL ITM strikes cost ₹31–34k a lot and failed the ₹30k premium cap; next-month strikes had spreads of
30–150% and were filtered out. The strategist chose the **CRUDEOILM** ATM call: delta 0.52, about ₹3k a lot,
the most liquid mini strike, decaying about 3.6% a day with two weeks to expiry.
:::

## 3. Review, gate and exits

The desk analyst reviews the chosen option with its Greeks; the risk gate checks the premium cap and lot limits;
the underlying's stop and target become premium levels via delta, with a floor at the desk's maximum premium
loss. The position is then managed like any other: stop, target, breakeven, trailing and session square-off.

## Charges

NSE/BSE options pay STT on the sell premium. MCX options pay **CTT** (0.05% on the sell premium) and the MCX
options transaction charge instead. Brokerage, SEBI fees, stamp duty and GST apply to both.
