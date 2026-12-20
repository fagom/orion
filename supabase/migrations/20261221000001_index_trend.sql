-- Index trend desk (paper): daily trend signal on NIFTY / BANKNIFTY -> next-session ITM calls 30-75 days out,
-- rolled before expiry, sold when the trend ends.

create table public.trd_runs (
  id             uuid primary key default gen_random_uuid(),
  started_at     timestamptz not null default now(),
  finished_at    timestamptz,
  trade_date     date not null,
  trigger        text not null default 'schedule',
  status         text not null default 'running',
  signals        integer not null default 0,
  states         jsonb not null default '{}'::jsonb,
  config_version integer,
  notes          jsonb not null default '[]'::jsonb,
  error          text,
  constraint trd_runs_status_chk check (status in ('running', 'succeeded', 'failed', 'no_data')),
  constraint trd_runs_trigger_chk check (trigger in ('schedule', 'manual'))
);

create index trd_runs_trade_date_idx on public.trd_runs (trade_date desc, started_at desc);

create table public.trd_signals (
  id            uuid primary key default gen_random_uuid(),
  created_at    timestamptz not null default now(),
  run_id        uuid references public.trd_runs (id) on delete set null,
  trade_date    date not null,
  symbol        text not null,
  action        text not null,
  reason        text,
  close         numeric(14, 2),
  status        text not null default 'pending',
  status_reason text,
  decided_at    timestamptz,
  constraint trd_signals_action_chk check (action in ('enter', 'exit')),
  constraint trd_signals_status_chk check (status in ('pending', 'filled', 'done', 'skipped', 'expired')),
  constraint trd_signals_day_uq unique (trade_date, symbol, action)
);

create index trd_signals_status_idx on public.trd_signals (status, trade_date);

create table public.trd_positions (
  id            uuid primary key default gen_random_uuid(),
  trade_id      uuid not null,
  signal_id     uuid references public.trd_signals (id) on delete set null,
  signal_date   date not null,
  symbol        text not null,
  option_symbol text not null,
  expiry        date not null,
  strike        numeric(14, 2) not null,
  lot           integer not null,
  lots          integer not null,
  qty           integer not null,
  status        text not null default 'open',
  entry_price   numeric(14, 2) not null,
  entry_at      timestamptz not null,
  entry_spot    numeric(14, 2),
  last_price    numeric(14, 2),
  last_at       timestamptz,
  exit_price    numeric(14, 2),
  exit_at       timestamptz,
  exit_reason   text,
  gross_pnl     numeric(14, 2),
  charges       numeric(14, 2),
  net_pnl       numeric(14, 2),
  constraint trd_positions_status_chk check (status in ('open', 'closed'))
);

create index trd_positions_status_idx on public.trd_positions (status, symbol);
create index trd_positions_trade_idx on public.trd_positions (trade_id);
