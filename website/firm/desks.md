# Desks

A desk is a configured trading book: instrument type, exchange, watchlist, session, timeframe, setups, exits,
capital and its analyst agent. Desks are edited on the dashboard and can be switched on or off.

| Desk | Instrument | Universe | Session (IST) | Bars | Entry and exit |
|---|---|---|---|---|---|
| **Index Options** | Buys 1 lot of a call/put on the index signal | NIFTY, BANKNIFTY, FINNIFTY, SENSEX | 09:15–15:30, last entry 14:30 | 15m | EMA pullback; stop, target and square-off at 15:15 |
| **Stock Options** | Buys 1 lot of a monthly call/put on the stock's signal | 12 liquid F&O stocks | 09:15–15:30, last entry 14:30 | 15m | EMA pullback; tighter liquidity floors than the index desk |
| **MCX Options** | Buys 1 lot of a call/put on the commodity future's signal (minis offered too) | CRUDEOIL (+CRUDEOILM), NATURALGAS (+NATURALGASM), GOLDM, SILVERM | 09:00–23:30, last entry 22:45 | 15m | EMA pullback, 2 ATR stop, breakeven at 1R, then a trailing stop 0.75R behind the best price |
| **Index Trend** | In-the-money index calls, 30–75 days out | NIFTY, BANKNIFTY | Signal after the close, trade at 15:15 the next session | Daily | 10-day average above the 50-day; exit when the trend ends or 3 ATR below the best close |
| **Post-results** | At-the-money monthly option on a stock | Most liquid F&O stocks | Nightly scan from 19:00, entry 09:20 | Daily | Follows the results-day reaction; held 5 sessions |
| **Long-term** | Delivery equities | 50 large caps | Weekly rebalance | Daily | Screen → research → PM, see [Long-term desk](/firm/longterm) |

These are the shipped defaults; every value is editable on the dashboard.

## The trend desks

- **Index Trend** holds for weeks, rolling to the next expiry when fewer than 15 days are left. It has no agent review.
- **Post-results** is experimental: in research, buying a NIFTY option on the same days did better, so treat it as a
  market-direction bet rather than a stock edge.

::: info Retired desks
Large-cap Intraday and MCX Futures have been removed. Their templates remain in the code for tests and replays.
:::

![Desk settings](/screenshots/desk.png){.shot}

## Sizing

- **Options desks** buy a fixed number of lots per trade (default **1**). The risk gate still caps the premium
  at a share of desk capital (10% by default), so an expensive contract is filtered out rather than shrunk.
- When even one lot risks too much, the signal is recorded as a *blocked*
  decision with the reason, instead of silently disappearing.

## MCX contracts

MCX quantities are in lots; the money per point comes from the contract spec (for example CRUDEOIL ×100,
CRUDEOILM ×10, NATURALGAS ×1250, NATURALGASM ×250, GOLDM ×10, SILVERM ×5). The MCX desk scans the
**front-month future**, rolling a few days before expiry.
