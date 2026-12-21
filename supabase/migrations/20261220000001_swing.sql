-- Post-results desk (paper): nightly bhavcopy scan -> signals -> next-morning option buys -> exit after N sessions.

create table public.sw_runs (
  id           uuid primary key default gen_random_uuid(),
  started_at   timestamptz not null default now(),
  finished_at  timestamptz,
  trade_date   date not null,
  trigger      text not null default 'schedule',
  status       text not null default 'running',
  stocks       integer not null default 0,
  signals      integer not null default 0,
  config_version integer,
  notes        jsonb not null default '[]'::jsonb,
  error        text,
  constraint sw_runs_status_chk check (status in ('running', 'succeeded', 'failed', 'no_data')),
  constraint sw_runs_trigger_chk check (trigger in ('schedule', 'manual'))
);

create index sw_runs_trade_date_idx on public.sw_runs (trade_date desc, started_at desc);

create table public.sw_signals (
  id            uuid primary key default gen_random_uuid(),
  created_at    timestamptz not null default now(),
  run_id        uuid references public.sw_runs (id) on delete set null,
  trade_date    date not null,
  symbol        text not null,
  side          text not null,
  expiry        date not null,
  strike        numeric(14, 2) not null,
  option_symbol text not null,
  lot           integer,
  ref_price     numeric(14, 2) not null,
  z             numeric(8, 3) not null,
  iv_before     numeric(8, 4),
  iv_after      numeric(8, 4),
  liq_rank      integer,
  future        numeric(14, 2),
  status        text not null default 'pending',
  status_reason text,
  decided_at    timestamptz,
  constraint sw_signals_side_chk check (side in ('CE', 'PE')),
  constraint sw_signals_status_chk check (status in ('pending', 'filled', 'skipped', 'expired')),
  constraint sw_signals_day_symbol_uq unique (trade_date, symbol)
);

create index sw_signals_status_idx on public.sw_signals (status, trade_date);

create table public.sw_positions (
  id            uuid primary key default gen_random_uuid(),
  signal_id     uuid references public.sw_signals (id) on delete set null,
  symbol        text not null,
  option_symbol text not null,
  side          text not null,
  expiry        date not null,
  strike        numeric(14, 2) not null,
  lot           integer not null,
  lots          integer not null,
  qty           integer not null,
  status        text not null default 'open',
  entry_price   numeric(14, 2) not null,
  entry_at      timestamptz not null,
  exit_due      date not null,
  last_price    numeric(14, 2),
  last_at       timestamptz,
  exit_price    numeric(14, 2),
  exit_at       timestamptz,
  exit_reason   text,
  gross_pnl     numeric(14, 2),
  charges       numeric(14, 2),
  net_pnl       numeric(14, 2),
  constraint sw_positions_status_chk check (status in ('open', 'closed'))
);

create index sw_positions_status_idx on public.sw_positions (status, exit_due);
