# Orion

<img src="apps/web/public/icon-512.png" width="72" align="right" alt="Orion logo" />

An agent-run **paper** trading firm for Indian markets. Orion trades index, stock and MCX commodity options, runs
trend desks on indices and crypto, and keeps a long-term investing book. Every decision is proposed by deterministic code, reviewed by
LLM agents arranged like a firm (desk analysts, a CIO, a risk officer), checked by a hard risk gate, and filled
on paper. Every step is recorded and shown on the dashboard.

Market data comes from your own [OpenAlgo](https://github.com/marketcalls/openalgo) instance, and Orion only
ever **reads** from it. No order ever reaches a broker: Orion cannot place, modify or cancel orders. The look
and the org-chart idea come from [Paperclip](https://github.com/paperclipai/paperclip).

![Overview](docs/screenshots/overview.png)

**Documentation:** https://fagom.github.io/orion/

> **Not investment advice.** Orion is a research and paper-trading tool. Its results are simulations with
> modelled fills and charges, and small samples. Nothing here is a recommendation to trade.

---

## Contents

- [What it does](#what-it-does)
- [How Orion depends on OpenAlgo](#how-orion-depends-on-openalgo)
- [Desks](#desks)
- [The agents](#the-agents)
- [Life of an intraday trade](#life-of-an-intraday-trade)
- [Setups and exits](#setups-and-exits)
- [Risk controls](#risk-controls)
- [Long-term investing desk](#long-term-investing-desk)
- [Market data recorder](#market-data-recorder)
- [Research and backtesting](#research-and-backtesting)
- [Configuration](#configuration)
- [Dashboard tour](#dashboard-tour)
- [Run it locally](#run-it-locally)
- [Deploy to a server](#deploy-to-a-server)
- [Project layout](#project-layout)
- [Tests](#tests)
- [Credits](#credits)

## What it does

- **Scans** each desk's watchlist at every bar close, at clock boundaries (09:20, 09:25, … for 5-minute bars),
  for rule-based setups: EMA pullback, opening-range breakout, liquidity sweep, supply/demand zone, fair value
  gap.
- **Reviews** each candidate with LLM agents (Anthropic Claude). An agent can approve, reject or *reduce* a
  trade. It can never create a trade or make one bigger.
- **Gates** whatever survives with deterministic risk rules (kill switch, daily loss, position and sector caps,
  and more). The gate always has the final say.
- **Fills on paper** at the next quote plus slippage, then manages the position: stop, target, partial profit,
  breakeven, trailing stop, time stop and session square-off. Indian charges (brokerage, STT, exchange, SEBI,
  stamp duty, GST) are applied to every fill.
- **Watches your real account (read-only)** and halts the firm for the day if the real or paper loss passes
  your limits.
- **Records** option and futures candles plus option-chain snapshots every day. Expired contracts disappear
  from brokers, so this is the only way to backtest options later.
- **Explains itself**: every decision page shows the scanner's reasoning, each agent's verdict, the risk-gate
  checks, the fill, and the exact config versions used.

## How Orion depends on OpenAlgo

[OpenAlgo](https://github.com/marketcalls/openalgo) is an open-source, self-hosted bridge to Indian brokers
(Zerodha, Dhan, Angel One, Fyers and many more) with one uniform REST API. Orion uses it as its **only window to
the market**: all prices, candles, option chains, Greeks, the trading calendar and the read-only account view
come from it.

```
                    ┌────────────────────────── your OpenAlgo instance ──────────────────────────┐
  broker (Dhan,     │  /api/v1/history  quotes  multiquotes  depth  optionchain  optiongreeks    │
  Zerodha, …) ◀───▶ │  expiry  optionsymbol  search  market/timings  funds  positionbook  …      │
                    └──────────────────────────────────────▲─────────────────────────────────────┘
                                                           │  HTTPS + API key, read-only allowlist
                                                    ┌──────┴──────┐
                                                    │    Orion    │  scans, agents, risk gate,
                                                    │  (paper)    │  paper fills, recorder, UI
                                                    └─────────────┘
```

**Read-only by construction.** `services/firm/orion/data/openalgo_client.py` holds an explicit allowlist and
refuses any other endpoint *before* a request is built. The OpenAlgo SDK's order-capable `api` object is never
created; only its `openalgo.ta` indicator library is used.

| Used for | OpenAlgo endpoints |
|---|---|
| Candles for scanning, replay and the recorder | `history`, `intervals` |
| Live prices for fills and position monitoring | `quotes`, `multiquotes`, `depth` |
| Instruments, futures and option contracts | `symbol`, `search`, `expiry`, `optionsymbol`, `syntheticfuture` |
| Options analytics (strike choice, chain snapshots) | `optionchain`, `optiongreeks`, `multioptiongreeks` |
| Trading calendar and session times | `market/holidays`, `market/timings` |
| Charges and portfolio analytics | `charges`, `sectorrotation`, `portfolio/backtest`, `portfolio/tearsheet` |
| Account guard (read-only view of the real account) | `funds`, `positionbook`, `tradebook`, `holdings` |
| Health check | `ping` |

Never on the list: `placeorder`, `placesmartorder`, `modifyorder`, `cancelorder`, `closeposition`,
`analyzertoggle`, or anything else that changes the account or the OpenAlgo instance.

**What you need on the OpenAlgo side**

1. A running OpenAlgo instance, logged in to your broker. Most Indian brokers expire sessions daily, so log in
   to OpenAlgo each morning. If the broker session lapses, Orion's data calls fail: scans log the error and
   take no trades until data comes back.
2. An OpenAlgo API key (OpenAlgo → API Key), set as `ORION_OPENALGO_API_KEY`, and the instance URL as
   `ORION_OPENALGO_HOST`.
3. A broker plan that includes historical data and option chains, for the options and MCX desks.

Orion and OpenAlgo can run on the same machine (that is how the reference deployment runs) or apart.

## Desks

A desk is a configured trading book: instrument type, exchange, watchlist, session, timeframe, setups, exits,
capital and its analyst agent.

| Desk | Instrument | Universe | Session (IST) | Bars | Entry and exit |
|---|---|---|---|---|---|
| **Index Options** | Buys 1 lot of a call/put on the index signal | NIFTY, BANKNIFTY, FINNIFTY, SENSEX | 09:15–15:30, last entry 14:30 | 15m | EMA pullback; stop, target and square-off at 15:15 |
| **Stock Options** | Buys 1 lot of a monthly call/put on the stock's signal | 12 liquid F&O stocks | 09:15–15:30, last entry 14:30 | 15m | EMA pullback; tighter liquidity floors than the index desk |
| **MCX Options** | Buys 1 lot of a call/put on the commodity future's signal (minis offered too) | CRUDEOIL (+CRUDEOILM), NATURALGAS (+NATURALGASM), GOLDM, SILVERM | 09:00–23:30, last entry 22:45 | 15m | EMA pullback, 2 ATR stop, breakeven at 1R, then a trailing stop 0.75R behind the best price |
| **Crypto** | Perpetual futures, long and short | BTC, ETH, SOL | Around the clock | 4h | Two rules side by side: 55-bar Donchian breakout and EMA 20/50 cross, both with a 2 ATR stop |
| **Index Trend** | In-the-money index calls, 30–75 days out | NIFTY, BANKNIFTY | Signal after the close, trade at 15:15 the next session | Daily | 10-day average above the 50-day; exit when the trend ends or 3 ATR below the best close |
| **Post-results** | At-the-money monthly option on a stock | Most liquid F&O stocks | Nightly scan from 19:00, entry 09:20 | Daily | Follows the results-day reaction; held 5 sessions |
| **Long-term** | Delivery equities | 50 large caps | Weekly rebalance | Daily | Screen → research → PM (see below) |

These are the shipped defaults; every value is editable on the dashboard. The Crypto desk needs a second OpenAlgo
instance connected to a crypto broker (`ORION_CRYPTO_OPENALGO_HOST`, `ORION_CRYPTO_OPENALGO_API_KEY`); without a key
it stays off. Its prices are in USDT, and its P&L is converted to rupees at a configured rate on the shared pages.

The options desks trade the **underlying's** signal (the index, or on MCX the front-month future that the
commodity's options are written on) and buy one lot of an option. Which option is decided per signal:

1. **Chain analysis** (`firm/option_chain.py`, deterministic). For the nearest allowed expiry and the next one,
   and on MCX for the mini contract too (CRUDEOILM, NATURALGASM), Orion reads the option chain with Greeks from
   OpenAlgo and computes, per strike from ITM2 to OTM3: cost per lot, bid/ask spread, volume, OI, IV, delta,
   gamma, theta and **theta as % of the premium per day**, the premium expected if the target is hit, and the
   premium reward-to-risk after a session's decay. Hard filters (max spread, min volume and OI, max decay, the
   premium cap) remove what should never be bought, each with its reason.
2. **Options Strategist** (agent) picks one eligible contract, or **skips** the trade when nothing is worth the
   decay and spread. A skip is recorded as a vetoed decision with its reasons. If the strategist is off, out of
   budget or answers with something unusable, a rule picks the best eligible row (the mini when preferred).
   Alongside, Orion summarises the **whole chain** of the nearest expiry (`firm/chain_context.py`): OI walls ahead
   of and behind the entry in R, whether the target lies beyond the wall, PCR and its change today, ATM OI change,
   max pain, ATM IV rank and skew. These are facts for the agents and are stored on every decision; they filter
   nothing until `orion.backtest.chain_study` shows a pattern that holds.
3. The desk analyst reviews the chosen option with its Greeks; the risk gate checks the premium cap; the
   underlying's stop and target become premium levels via delta.

Each setup and direction is acted on (bought or skipped) at most once per underlying per day, which also bounds
the strategist's cost.

Desks, watchlists and everything else are editable on the dashboard. See [Configuration](#configuration).

## The agents

![Org chart](docs/screenshots/org.png)

| Agent | Role |
|---|---|
| **CIO** | Final reviewer on escalation: grey-zone scores, or when the day's loss passes a trigger |
| **Risk Officer** | Writes risk notes on open exposure and the day's state |
| **Options / Stock Options / Commodities / Crypto Analyst** | Each desk's reviewer: approve, reject or reduce with reasons |
| **Options Strategist** | On options desks, reads the chain's Greeks, IV, decay and liquidity and picks the strike and expiry (or skips) |
| **Journal** | Writes a post-mortem for every closed trade after each session |
| **Equity Research** | Writes theses for the long-term shortlist |
| **Portfolio Manager** | Proposes long-term buys and sells within the limits |
| **Strategy Researcher** | Every Saturday, studies how each options desk traded and proposes small changes; those that pass a replay test wait for your approval |

Each agent has a model, effort level, budget and authority limits (for example "may reduce but not below 0.5×").
Verdicts are structured JSON, validated against that authority, and stored with tokens, latency and cost. When
an agent fails or a budget runs out, the desk falls back to a strict deterministic threshold or to no trade, as
configured. Agents can be switched off per desk (review mode `deterministic`).

![Agent](docs/screenshots/agent.png)

## Life of an intraday trade

```
bar close (+5 s) ─▶ scanner: setup fires, score = setup quality × regime × higher-timeframe alignment
                ─▶ options desks only: Options Strategist picks the contract from the chain (or skips)
                ─▶ desk analyst agent ─▶ approve / reject / reduce (× size)
                ─▶ CIO, only on escalation
                ─▶ risk gate (deterministic, final)
                ─▶ paper fill at the next quote + slippage
                ─▶ monitor every 10 s: stop · target · partial · breakeven · trail · time stop · square-off
                ─▶ charges, P&L, journal post-mortem
```

![Decision](docs/screenshots/decision.png)

## Setups and exits

**Setups** (`services/firm/orion/quant/setups.py`, zones in `quant/zones.py`):

| Setup | Idea |
|---|---|
| EMA pullback | Trend continuation: enter on a pullback to the fast EMA in a trending regime |
| Opening-range breakout | Trade the first close outside the opening range |
| Liquidity sweep | Price runs a stop pool (previous-day high/low, equal highs/lows, swing points) and closes back inside |
| Supply/demand zone | First return to a fresh base that launched an impulsive move |
| Fair value gap | First retrace into a three-candle imbalance left by displacement |

Structure setups place the stop beyond the structure, with ATR buffers and caps, and target the next untouched
liquidity level, falling back to a fixed R multiple.

**Exits** (`firm/exits.py`) are set per desk: fixed stop/target, breakeven at *x*R, partial booking at *x*R,
an ATR trailing stop from *x*R, a time stop (close if not at *y*R after *n* bars), and the session square-off.
R is always measured from the initial stop.

Only EMA pullback has held up out of sample so far: on 5m index options with the trailing exit, and on 15m MCX
with a breakeven at 1R, then a trailing stop (both halves positive). The other setups lost in research and stay disabled. Samples are small; re-run the
research as more sessions are recorded.

## Risk controls

**Risk gate** (`risk/`), checked on every proposal: kill switch, trading window, daily loss limit, max trades,
max open positions, a cooldown between entries, duplicate positions, risk per trade, notional cap, symbol and sector
exposure, and the day halt. The gate can shrink a trade to fit or block it. Its checks show as chips on the
decision page.

**Account guard**: every 30 s it reads the real account through OpenAlgo (`funds`, `positionbook`) and Orion's
paper P&L, and halts new entries for the day when either loss limit is hit, closing the intraday desks' open paper
trades. A halt shows as a banner and an Inbox item.

**When OpenAlgo fails** (a timeout or an error answer), Orion carries on with what it has: stops are checked on every
trade that has a live price, the paper loss limit is still enforced, and a halt or square-off uses the last seen price.

## Long-term investing desk

![Portfolio](docs/screenshots/portfolio.png)

A delivery paper book (₹10,00,000 by default), rebalanced weekly (Friday 18:30 by default):

1. **Screen**: ranks the universe on relative strength, trend, volatility and drawdown, using daily candles
   from OpenAlgo.
2. **Equity Research** agent writes a thesis with a conviction score for each shortlisted name.
3. **Portfolio Manager** agent proposes buys and sells within the limits (position cap, sector cap, minimum
   cash).
4. Small orders are approved automatically. Larger ones wait in the **Inbox** for you to approve or reject.
5. Approved orders fill at the next market open, and holdings are marked to market during the day.

## Market data recorder

- **Evening (weekdays)**: 1-minute candles for the options and futures in play, plus the underlyings. A missed
  evening is caught up at the next start.
- **During market hours**: option-chain snapshots on clock slots (every 15 minutes by default) for the four
  indices and the stock-options names: price, OI, IV, bid/ask and Greeks for the nearest expiry. During MCX hours the same
  for CRUDEOIL, CRUDEOILM, NATURALGAS, NATURALGASM, GOLDM and SILVERM options, and the evening recording stores
  candles for their strikes near the money, so MCX option strategies can be backtested later.
- **Storage**: candles are written as monthly Parquet files (`<exchange>/<interval>/<symbol>/<YYYY-MM>.parquet`,
  zstd), about 22 bytes per candle and roughly 4–5 MB per trading day, when `ORION_CANDLES_DIR` is set.
  Otherwise they go to a Postgres table. Chain snapshots older than 30 days are moved to Parquet as well.

![Routines](docs/screenshots/routines.png)

## Research and backtesting

All research runs on recorded data, filling on 1-minute bars and scanning at bar boundaries, just like live
trading.

```sh
cd services/firm

# Replay a session through the real engine (deterministic and free, or with real agents, which is billed)
uv run python -m orion.backtest.replay --desk index-options --date 2026-11-28
uv run python -m orion.backtest.replay --desk index-options --from 2026-11-11 --to 2026-12-01 --agents

# Strategy research: setups × timeframes × exits, with a train/test split by date
uv run python -m orion.backtest.research --desk mcx-options --from 2026-10-19 --to 2026-12-01 \
    --timeframes 5m,15m --setups ema_pullback,fvg,liquidity_sweep --exits fixed,be1,trail,time --train 0.5
```

The research table reports trades, net and gross P&L after charges, expectancy, profit factor, win rate and a
t-statistic for both halves. Trust only variants that are positive in **both**.

### The Strategy Researcher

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

## Configuration

Every setting (firm, desks, agents, setups, scoring, risk, paper fills, account guard, recorder, long-term
limits, appearance) is a Pydantic model in `services/firm/orion/config/schema.py`, declared with `param(...)`
(label, section, bounds, widget, risk direction). The dashboard builds every form from the exported JSON Schema,
so a new field needs no frontend code.

- Each save creates a new **immutable version**. Stale saves are rejected (409), and every change goes to the
  activity log with a diff.
- Every decision stores the config versions it used, so any trade can be explained later.
- Defaults are seeded on first start (`config/defaults.py`) and never overwrite your edits.

![Desk settings](docs/screenshots/desk.png)

After changing the schema, refresh the UI test fixture:

```sh
cd services/firm && uv run python -c "import json; from orion.config.schema import KINDS; print(json.dumps([{'kind':k.kind,'title':k.title,'description':k.description,'singleton':k.singleton,'group':k.group,'schema':k.model.model_json_schema()} for k in KINDS.values()]))" > ../../apps/web/src/test/kinds.fixture.json
```

## Dashboard tour

Six menus, with each menu's pages as tabs. On a phone the menus sit in a bar at the bottom.

| Menu | Pages |
|---|---|
| **Overview** | **Day**: a timeline of the day's trades and ideas per desk, the next scan with a countdown, what needs you, what just happened and what is coming up. **Live**: decisions travelling scanner → strategist → analyst → CIO → risk gate → fill. **Floor**: desk status, open positions, "Scan now". **Inbox**: orders to approve, trading halts. **Expiries** |
| **Charts** | TradingView-style charts for every instrument the desks follow: 1m to monthly with a countdown to the candle's close, candles or Heikin-Ashi, 29 indicators, drawing tools, a live last candle, and Orion's own paper trades with their stops and targets |
| **Trades** | **Decisions**: every proposal with its full timeline. **Positions**: open and closed paper trades. **Results**: 14-day charts. **Journal**: expectancy by desk and setup, plus post-mortems |
| **Desks** | All desks and their settings, the long-term **Portfolio**, and the **Index trend**, **Post-results** and **Crypto** desks |
| **Team** | Each agent's settings, runs, audit trail and costs; the org chart |
| **Settings** | Every setting, versioned and audited: risk, strategies, routines (schedules, recorder runs, latest option chains), alerts, phone widget, activity, system |

The **eye button** blurs every amount, for when the screen is in view of others. Light and dark themes are both supported.

![Live view](docs/screenshots/live.png)

![Charts](docs/screenshots/charts.png)

<details><summary>More screenshots</summary>

![Floor](docs/screenshots/floor.png)
![Positions](docs/screenshots/positions.png)
![Journal](docs/screenshots/journal.png)

</details>

*Screenshots from the reference deployment, taken with amounts hidden. All trading shown is paper.*

## Run it locally

Prerequisites: Docker, [uv](https://docs.astral.sh/uv/), pnpm, the [Supabase CLI](https://supabase.com/docs/guides/cli)
(used for the local Postgres), a running OpenAlgo instance, and an Anthropic API key.

```sh
cp services/firm/.env.example services/firm/.env   # add ORION_OPENALGO_HOST, ORION_OPENALGO_API_KEY, ORION_ANTHROPIC_API_KEY
./orion start                                      # everything, in the background
```

`./orion start` checks the prerequisites, starts the local database, applies migrations, syncs dependencies,
builds the dashboard when its source changed, and runs one process that serves **http://127.0.0.1:8100** and
runs the firm (scanners, monitor, account guard, recorder).

| Command | |
|---|---|
| `./orion status` | Is it up? What is the firm doing? Account balance, day P&L, halt state |
| `./orion logs` | Follow the log |
| `./orion restart` / `./orion stop` | `stop --all` also stops the local database |
| `./orion autostart on` | Start at login and restart if it dies (macOS launchd). Recommended: the recorder must not miss evenings |

Locally, sign-in is off unless you set `ORION_AUTH_SECRET` (or the Supabase Auth variables).

### Settings

| Variable | Purpose |
|---|---|
| `ORION_DATABASE_URL` | Postgres (SQLAlchemy URL, `postgresql+psycopg://…`) |
| `ORION_OPENALGO_HOST`, `ORION_OPENALGO_API_KEY` | Your OpenAlgo instance |
| `ORION_CRYPTO_OPENALGO_HOST`, `ORION_CRYPTO_OPENALGO_API_KEY` | Optional: a second OpenAlgo instance on a crypto broker, for the Crypto desk |
| `ORION_ANTHROPIC_API_KEY` | For the agents |
| `ORION_CANDLES_DIR` | Store candles as Parquet files here (recommended) |
| `ORION_RUN_FIRM` | `1` runs the firm inside the API process; `0` serves the dashboard only |
| `ORION_AUTH_SECRET` | Turns on built-in sign-in (32+ characters; signs session tokens) |
| `ORION_SUPABASE_URL`, `…_ANON_KEY`, `…_SERVICE_KEY` | Alternative: sign in with Supabase Auth |

## Deploy to a server

`deploy/` holds a complete single-server setup, used for the reference deployment on an Ubuntu EC2 instance next
to OpenAlgo:

- **systemd** service (`orion.service`): one uvicorn worker on `127.0.0.1:8110` (the firm runner lives inside
  it), memory-capped, sandboxed.
- **nginx** site with Let's Encrypt TLS (`nginx-capital.conf`, then `certbot --nginx`).
- **Postgres 18** in Docker on `127.0.0.1:5433`, memory-capped (`server-db-setup.sh`). It also generates the
  database password and the sign-in secret into `/etc/orion/orion.env`.
- **Sign-in**: like OpenAlgo, the first visit runs a one-time setup (username, email, password) that creates the
  administrator. After that, sign in with email or username. Passwords are scrypt-hashed, sessions live in
  httpOnly cookies, failed attempts are rate-limited, and signing out revokes every session.

```sh
export ORION_HOST=ubuntu@<server> ORION_SSH_KEY=<path/to/key.pem>
ssh -i $ORION_SSH_KEY $ORION_HOST 'sudo install -d -o $USER -m 755 /opt/orion'
deploy/deploy.sh --sync-only                                        # first copy of the code
ssh -i $ORION_SSH_KEY $ORION_HOST 'bash /opt/orion/deploy/server-setup.sh && bash /opt/orion/deploy/server-db-setup.sh'
#   then add the OpenAlgo and Anthropic keys to /etc/orion/orion.env (see deploy/orion.env.example)
deploy/copy-data.sh                                                 # optional: copy local data to the server
deploy/deploy.sh                                                    # every release: build, sync, deps, migrations, restart
```

Never commit the real `orion.env`. It lives only on the server (`root:orion`, mode 640).

## Project layout

```
services/firm/            Python core (FastAPI, SQLAlchemy, pandas, openalgo.ta, anthropic)
  orion/api/              HTTP API, sign-in
  orion/config/           versioned, schema-driven configuration
  orion/data/             OpenAlgo read client, candle store (Postgres or Parquet), recorder
  orion/quant/            indicators, regimes, setups, liquidity/supply-demand/FVG zones
  orion/firm/             runner, intraday desk engine, exits, ledger, agent review, journal, scheduling
  orion/risk/             risk gate, account guard
  orion/paper/            paper fills and Indian charges
  orion/longterm/         screen, sizing, research/PM desk
  orion/trend/            index trend desk
  orion/swing/            post-results desk
  orion/crypto/           crypto trend desk
  orion/backtest/         session replay, strategy research
  orion/research/         the Strategy Researcher: weekly study, replay tests, approvals
  orion/llm/              agent gateway (structured verdicts, budgets, cost tracking)
apps/web/                 dashboard (React 19, Vite, Tailwind v4, TanStack Query)
supabase/migrations/      schema, forward-only
deploy/                   server setup and deploy scripts
```

## Tests

```sh
cd services/firm && uv run pytest          # DB tests use a throwaway orion_test database
cd apps/web && pnpm test && pnpm typecheck
```

## Credits

- [OpenAlgo](https://github.com/marketcalls/openalgo) for broker connectivity, market data and the `openalgo.ta`
  indicator library.
- [Paperclip](https://github.com/paperclipai/paperclip) (MIT) for the design tokens, UI primitives and the idea of
  a company of agents. See `apps/web/THIRD_PARTY_NOTICES.md`.
- Inter and Paper Mono fonts (SIL OFL 1.1).
