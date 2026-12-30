# Run it locally

## Prerequisites

- Docker
- [uv](https://docs.astral.sh/uv/) and pnpm
- The [Supabase CLI](https://supabase.com/docs/guides/cli), used for the local Postgres
- A running [OpenAlgo](https://github.com/marketcalls/openalgo) instance, logged in to your broker
- An Anthropic API key, for the agents

## Start

```sh
git clone https://github.com/fagom/orion && cd orion
cp services/firm/.env.example services/firm/.env
# add ORION_OPENALGO_HOST, ORION_OPENALGO_API_KEY, ORION_ANTHROPIC_API_KEY
./orion start
```

`./orion start` checks the prerequisites, starts the local database, applies migrations, syncs dependencies,
builds the dashboard when its source changed, and runs one process that serves **http://127.0.0.1:8100** and
runs the firm (scanners, monitor, account guard, recorder).

## Everyday commands

| Command | What it does |
|---|---|
| `./orion status` | Is it up? What is the firm doing? Account balance, day P&L, halt state |
| `./orion logs` | Follow the log |
| `./orion restart` / `./orion stop` | `stop --all` also stops the local database |
| `./orion autostart on` | Start at login and restart if it dies (macOS launchd) |

::: tip Keep it running in the evening
The recorder stores candles and option chains after the close. A missed evening is caught up at the next
start, but `./orion autostart on` avoids gaps.
:::

## Settings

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

Locally, sign-in is off unless you set `ORION_AUTH_SECRET` (or the Supabase Auth variables).
