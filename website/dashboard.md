# Dashboard tour

![Overview](/screenshots/overview.png){.shot}

Six menus, with each menu's pages as tabs. On a phone the menus sit in a bar at the bottom.

| Menu | Pages |
|---|---|
| **Overview** | Day, Live, Floor, Inbox (orders to approve, trading halts), Expiries |
| **Charts** | Candles for every followed instrument, with indicators, drawing tools and Orion's own trades |
| **Trades** | Decisions (every proposal with its full timeline), Positions, Results (14-day charts), Journal |
| **Desks** | All desks and their settings, the long-term Portfolio, Index trend, Post-results |
| **Team** | Agents (settings, runs, audit trail, costs), Org chart, Costs |
| **Settings** | All settings, Risk, Strategies, Routines (schedules, recorder runs, latest option chains), Alerts, Phone widget, Activity, System |

**Hide amounts:** the eye button blurs every amount in the app, for when the screen is in view of others. The choice is
remembered in that browser. The sun/moon button switches between the light and dark themes.

## Overview

The **Day** tab answers "what is the firm doing?" at a glance:

- **Next scan**: which desks scan next, with a countdown.
- **Figures**: paper and account P&L, account balance, how much of the daily limit is used, AI spend, agents on duty.
- **Timeline**: one lane per desk. Bars are trades, dots are ideas that were not taken, the vertical line is now.
- **Morning brief**: GIFT Nifty, Nifty, India VIX, crude, natural gas and gold, what foreign and Indian funds bought or
  sold, and a few headlines that open at their source. For reading only: no agent or trading rule sees it. *Settings → Market
  brief* sets the number of headlines or turns it off.
- **Closing brief**: takes the morning brief's place from about 15:40 until 06:00 on the next weekday. Index closes, where
  Nifty finished in its range, the strongest and weakest sectors, fund flows (NSE publishes the day's in the evening) and
  headlines since the close.
- **Needs you / Just happened / Coming up**: approvals and halts, the latest events, and the rest of the day's schedule.

## Live

![Live](/screenshots/live.png){.shot}

The **Live** tab shows the firm working, from `GET /api/live`:

- **Desks**: a radar sweeps while a desk's scanner runs; otherwise the countdown to its next scan.
- **Decision pipeline**: one lane per decision through *Scanner → Strike pick → Desk analyst → CIO → Risk gate → Paper fill*. A new decision animates along its lane and stops where it ended: a red ✕ where an agent rejected it, an amber shield where the risk gate blocked it, a check when it filled. Hover a station for the agent's note; click a lane for the decision. **Replay latest** plays the newest one again.
- **Agents**: a pulsing ring and "thinking" dots while an agent works; its latest verdict (approve, reject, picked, wrote) types itself out when it lands.
- **Feed**: proposals, every agent verdict with all its reasons and risks, gate results, fills, exits with P&L, and scans that found setups, newest first.

Everything polls every 3 seconds; only events that arrive while the page is open animate, and nothing moves under *reduce motion*.

## Charts

![Charts](/screenshots/charts.png){.shot}

**Charts** draws any instrument the desks follow, or any symbol OpenAlgo can find:

- **Instruments**: the picker groups what the firm follows: indices, the MCX front-month futures (worked out automatically), stocks on the desks, open positions and the long-term universe. Type to search everything else.
- **Timeframes**: 1m, 3m, 5m, 15m, 30m, 1h, 4h, daily, weekly and monthly. Scrolling left loads older history; 3m, 30m, 4h, weekly and monthly are built from the broker's finer bars, anchored at the session open (09:15 NSE, 09:00 MCX). Expired contracts fall back to the recorder's candles.
- **Candle countdown**: while the market is open, the time left in the current candle shows next to the timeframe.
- **Chart types**: candles, hollow candles, Heikin-Ashi, OHLC bars and area. Volume bars sit along the bottom of the chart; the same menu turns them off.
- **Indicators**: EMA, SMA, session VWAP, Supertrend, Bollinger bands, pivots with the central pivot range and previous high/low, Parabolic SAR, plus RSI, MACD, ATR, ADX/DMI, stochastic (KDJ), CCI, Williams %R, OBV and more below the chart. Every parameter is editable.
- **Drawing tools**: trend line, ray, extended, horizontal and vertical lines, parallel channel, Fibonacci retracement, rectangle, a measure tool (change, percent and bars), price labels and notes, with magnet, lock and hide. Drawings are saved per symbol in the browser.
- **Live**: during market hours the last candle follows the live price stream (or a poll every few seconds if the stream is down) and re-syncs with the broker every minute.
- **Orion's trades**: entries and exits with net P&L, and the stop and target of open positions. Option trades sit on the underlying's chart at the index level the signal fired at, labelled with the contract and premium.

## Floor

![Floor](/screenshots/floor.png){.shot}

## Positions

![Positions](/screenshots/positions.png){.shot}

## Journal

![Journal](/screenshots/journal.png){.shot}

*Screenshots from the reference deployment, taken with amounts hidden. All trading shown is paper.*
