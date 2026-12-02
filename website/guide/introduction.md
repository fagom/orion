# Introduction

Orion is an agent-run **paper** trading firm for Indian markets. It trades NSE/BSE index options, MCX
commodity options and futures, and runs a long-term investing book. Intraday cash equities are supported too.

Every decision is **proposed by deterministic code**, **reviewed by LLM agents** arranged like a firm (desk
analysts, an Options Strategist, a CIO, a risk officer), **checked by a hard risk gate**, and **filled on paper**.
Every step is recorded and shown on the dashboard.

![The trading floor](/screenshots/floor.png){.shot}

::: warning Not investment advice
Orion is a research and paper-trading tool. Its results are simulations with modelled fills and charges, and
small samples. Nothing here is a recommendation to trade.
:::

## What it does

- **Scans** each desk's watchlist at every bar close, on clock boundaries (09:20, 09:25, … for 5-minute bars),
  for rule-based setups: EMA pullback, opening-range breakout, liquidity sweep, supply/demand zone, fair value
  gap.
- **Picks the option** on options desks: the Options Strategist reads the live chain's Greeks, decay, IV and
  liquidity, and chooses a strike and expiry, or skips. See [Options & the Strategist](/firm/options).
- **Reviews** each candidate with LLM agents (Anthropic Claude). An agent can approve, reject or *reduce* a
  trade. It can never create a trade or make one bigger.
- **Gates** whatever survives with deterministic risk rules (kill switch, daily loss, position, premium and
  sector caps, and more). The gate always has the final say.
- **Fills on paper** at the next quote plus slippage, then manages the position: stop, target, partial profit,
  breakeven, trailing stop, time stop and session square-off. Indian charges (brokerage, STT/CTT, exchange,
  SEBI, stamp duty, GST) are applied to every fill.
- **Watches your real account (read-only)** and halts the firm for the day if the real or paper loss passes
  your limits.
- **Records** option and futures candles plus option-chain snapshots every day. Expired contracts disappear
  from brokers, so this is the only way to backtest options later.
- **Explains itself**: every decision page shows the scanner's reasoning, each agent's verdict, the risk-gate
  checks, the fill, and the exact config versions used.
- **Tells you**: push alerts on entries, exits and halts, and an iPhone home-screen widget.

## Where to go next

<div class="vp-doc">

| If you want to… | Read |
|---|---|
| Run it on your laptop | [Run it locally](/guide/quickstart) |
| Understand the safety model | [OpenAlgo (read-only)](/guide/openalgo) and [Risk controls](/firm/risk) |
| See how a trade is made | [Life of a trade](/firm/lifecycle) |
| Put it on a server | [Deploy to a server](/guide/deploy) |

</div>

## Credits

- [OpenAlgo](https://github.com/marketcalls/openalgo) for broker connectivity, market data and the
  `openalgo.ta` indicator library.
- [Paperclip](https://github.com/paperclipai/paperclip) (MIT) for the design tokens, UI primitives and the idea
  of a company of agents.
- Inter and Paper Mono fonts (SIL OFL 1.1).
