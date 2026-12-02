-- Market data recorder. OpenAlgo/Dhan drop expired contracts from their master
-- list, so their history becomes unreachable after expiry. Orion records option
-- and futures candles (into `candles`) and option-chain snapshots itself.

create table public.chain_snapshots (
  id              bigint generated always as identity primary key,
  taken_at        timestamptz not null default now(),
  underlying      text not null,
  exchange        text not null,
  expiry          date not null,
  underlying_ltp  numeric(18, 4),
  atm_strike      numeric(18, 4),
  forward_price   numeric(18, 4),
  chain           jsonb not null
);

create index chain_snapshots_lookup_idx on public.chain_snapshots (underlying, expiry, taken_at desc);

create table public.recorder_runs (
  id           uuid primary key default gen_random_uuid(),
  kind         text not null,
  started_at   timestamptz not null default now(),
  finished_at  timestamptz,
  contracts    integer not null default 0,
  bars         integer not null default 0,
  snapshots    integer not null default 0,
  errors       jsonb not null default '[]'::jsonb,
  constraint recorder_runs_kind_chk check (kind in ('eod', 'chain'))
);

create index recorder_runs_started_idx on public.recorder_runs (started_at desc);

alter table public.chain_snapshots enable row level security;
alter table public.recorder_runs   enable row level security;
