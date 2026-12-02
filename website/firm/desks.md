# Desks

A desk is a configured trading book: instrument type, exchange, watchlist, session, timeframe, setups, exits,
capital and its analyst agent. Desks are edited on the dashboard and can be switched on or off.

| Desk | Instrument | Universe | Session | Bars | Setup and exit |
|---|---|---|---|---|---|
| **Index Options** | Buys 1 lot of a call/put on the index signal | NIFTY, BANKNIFTY, FINNIFTY, SENSEX | 09:15–15:30 | 5m | EMA pullback, 2 ATR stop, partial at 1R, trailing exit |
| **MCX Options** | Buys 1 lot of a call/put on the commodity future's signal; minis offered too | CRUDEOIL (+CRUDEOILM), NATURALGAS (+NATURALGASM), GOLDM, SILVERM | 17:00–23:30 | 15m | EMA pullback, 2 ATR stop, breakeven at 1R, then a trailing stop 0.75R behind the best price |
| **MCX Futures** | Commodity futures | CRUDEOIL, NATURALGAS, GOLDM, SILVERM | 17:00–23:30 | 15m | EMA pullback, 2 ATR stop, breakeven at 1R, then a trailing stop 0.75R behind the best price |
| **Large-cap Intraday** | Cash equities (MIS) | 20 liquid NSE large caps | 09:15–15:30, last entry 15:00 | 5m | EMA pullback |
| **Long-term** | Delivery equities | 50 large caps | Weekly rebalance | Daily | Screen → research → PM, see [Long-term desk](/firm/longterm) |

::: info Large-cap intraday
The large-cap desk did not hold up in research or live paper trading, and is switched off in the reference
deployment. It remains available.
:::

![Desk settings](/screenshots/desk.png){.shot}

## Sizing

- **Options desks** buy a fixed number of lots per trade (default **1**). The risk gate still caps the premium
  at a share of desk capital (10% by default), so an expensive contract is filtered out rather than shrunk.
- **Futures and equity desks** size by risk: a share of desk capital per trade, divided by the distance to the
  stop times the contract multiplier. When even one lot risks too much, the signal is recorded as a *blocked*
  decision with the reason, instead of silently disappearing.

## MCX contracts

MCX quantities are in lots; the money per point comes from the contract spec (for example CRUDEOIL ×100,
CRUDEOILM ×10, NATURALGAS ×1250, NATURALGASM ×250, GOLDM ×10, SILVERM ×5). The MCX desks scan the
**front-month future**, rolling a few days before expiry.
