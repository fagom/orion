-- Crypto trend desk (paper): 4-hour Donchian and EMA-cross rules on BTC / ETH / SOL perpetual futures from the
-- crypto OpenAlgo instance. Prices, fees and P&L are in USDT. Each rule keeps its own book.

create table public.cr_runs (
  id             uuid primary key default gen_random_uuid(),
  started_at     timestamptz not null default now(),
  finished_at    timestamptz,
  bar_ts         timestamptz not null,
  trigger        text not null default 'schedule',
  status         text not null default 'running',
  signals        integer not null default 0,
  states         jsonb not null default '{}'::jsonb,
  config_version integer,
  notes          jsonb not null default '[]'::jsonb,
  error          text,
  constraint cr_runs_status_chk check (status in ('running', 'succeeded', 'failed', 'no_data')),
  constraint cr_runs_trigger_chk check (trigger in ('schedule', 'manual'))
);

create index cr_runs_bar_idx on public.cr_runs (bar_ts desc, started_at desc);

create table public.cr_signals (
  id            uuid primary key default gen_random_uuid(),
  created_at    timestamptz not null default now(),
  run_id        uuid references public.cr_runs (id) on delete set null,
  bar_ts        timestamptz not null,
  symbol        text not null,
  strategy      text not null,
  action        text not null,
  side          text not null,
  reason        text,
  close         numeric(20, 8),
  stop          numeric(20, 8),
  status        text not null default 'pending',
  status_reason text,
  review        jsonb not null default '{}'::jsonb,
  decided_at    timestamptz,
  constraint cr_signals_action_chk check (action in ('enter', 'exit')),
  constraint cr_signals_side_chk check (side in ('BUY', 'SELL')),
  constraint cr_signals_status_chk check (status in ('pending', 'filled', 'done', 'skipped', 'vetoed', 'failed')),
  constraint cr_signals_bar_uq unique (bar_ts, symbol, strategy, action)
);

create index cr_signals_bar_idx on public.cr_signals (bar_ts desc, created_at desc);

create table public.cr_positions (
  id            uuid primary key default gen_random_uuid(),
  signal_id     uuid references public.cr_signals (id) on delete set null,
  strategy      text not null,
  symbol        text not null,
  side          text not null,
  qty           numeric(20, 8) not null,
  status        text not null default 'open',
  entry_price   numeric(20, 8) not null,
  entry_at      timestamptz not null,
  initial_stop  numeric(20, 8) not null,
  stop          numeric(20, 8) not null,
  last_price    numeric(20, 8),
  last_at       timestamptz,
  exit_price    numeric(20, 8),
  exit_at       timestamptz,
  exit_reason   text,
  gross_pnl     numeric(18, 4),
  fees          numeric(18, 4),
  net_pnl       numeric(18, 4),
  constraint cr_positions_side_chk check (side in ('BUY', 'SELL')),
  constraint cr_positions_status_chk check (status in ('open', 'closed'))
);

create index cr_positions_status_idx on public.cr_positions (status, symbol, strategy);
create unique index cr_positions_one_open_uq on public.cr_positions (symbol, strategy) where status = 'open';
