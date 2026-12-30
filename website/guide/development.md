# Project layout and tests

```
services/firm/            Python core (FastAPI, SQLAlchemy, pandas, openalgo.ta, anthropic)
  orion/api/              HTTP API, sign-in, widget, push
  orion/config/           versioned, schema-driven configuration
  orion/data/             OpenAlgo read client, candle store (Postgres or Parquet), recorder
  orion/quant/            indicators, regimes, setups, liquidity/supply-demand/FVG zones
  orion/firm/             runner, intraday desk engine, option chain analysis, exits, ledger,
                          agent review, journal, scheduling
  orion/risk/             risk gate, account guard
  orion/paper/            paper fills and Indian charges
  orion/notify/           web push alerts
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
website/                  this documentation site (VitePress)
```

## Tests

```sh
cd services/firm && uv run pytest          # DB tests use a throwaway orion_test database
cd apps/web && pnpm test && pnpm typecheck
```

## This site

```sh
cd website && npm install && npm run dev   # http://localhost:5173/orion/
```

It is built and published to GitHub Pages by `.github/workflows/docs.yml` on every push to `main` that touches
`website/` or `docs/screenshots/`.
