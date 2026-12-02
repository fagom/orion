-- Long-term investing desk: weekly screen → research theses → portfolio manager
-- proposals → deterministic sizing → approvals → paper CNC fills.

create table public.lt_runs (
  id            uuid primary key default gen_random_uuid(),
  started_at    timestamptz not null default now(),
  finished_at   timestamptz,
  trigger       text not null default 'schedule',
  status        text not null default 'running',
  screened      integer not null default 0,
  shortlisted   integer not null default 0,
  orders        integer not null default 0,
  pm_summary    text,
  mode          text not null default 'agents',
  config_versions jsonb not null default '{}'::jsonb,
  error         text,
  constraint lt_runs_status_chk check (status in ('running', 'succeeded', 'failed')),
  constraint lt_runs_trigger_chk check (trigger in ('schedule', 'manual'))
);

create index lt_runs_started_idx on public.lt_runs (started_at desc);

create table public.lt_screens (
  id           bigint generated always as identity primary key,
  run_id       uuid not null references public.lt_runs (id) on delete cascade,
  symbol       text not null,
  rank         integer,
  score        numeric(8, 3),
  eligible     boolean not null,
  shortlisted  boolean not null default false,
  metrics      jsonb not null default '{}'::jsonb,
  constraint lt_screens_run_symbol_uq unique (run_id, symbol)
);

create table public.lt_theses (
  id            uuid primary key default gen_random_uuid(),
  created_at    timestamptz not null default now(),
  run_id        uuid not null references public.lt_runs (id) on delete cascade,
  symbol        text not null,
  agent_run_id  uuid,
  conviction    integer not null,
  thesis        text not null,
  risks         jsonb not null default '[]'::jsonb,
  invalidation  text not null,
  constraint lt_theses_conviction_chk check (conviction between 1 and 5),
  constraint lt_theses_run_symbol_uq unique (run_id, symbol)
);

create index lt_theses_symbol_idx on public.lt_theses (symbol, created_at desc);

create table public.lt_orders (
  id                 uuid primary key default gen_random_uuid(),
  created_at         timestamptz not null default now(),
  run_id             uuid references public.lt_runs (id) on delete set null,
  symbol             text not null,
  side               text not null,
  qty                integer not null,
  est_price          numeric(18, 4) not null,
  notional           numeric(18, 2) not null,
  target_weight_pct  numeric(8, 3),
  action             text not null,
  reason             text not null,
  status             text not null,
  approval_required  boolean not null default false,
  decided_at         timestamptz,
  decided_by         text,
  fill_price         numeric(18, 4),
  filled_at          timestamptz,
  charges            numeric(18, 2),
  constraint lt_orders_side_chk check (side in ('BUY', 'SELL')),
  constraint lt_orders_qty_chk check (qty > 0),
  constraint lt_orders_status_chk check (
    status in ('pending_approval', 'approved', 'rejected', 'filled', 'cancelled')
  )
);

create index lt_orders_status_idx on public.lt_orders (status, created_at);
create index lt_orders_run_idx on public.lt_orders (run_id);

create table public.lt_holdings (
  symbol         text primary key,
  qty            integer not null,
  avg_cost       numeric(18, 4) not null,
  opened_at      timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  last_price     numeric(18, 4),
  last_price_at  timestamptz,
  constraint lt_holdings_qty_chk check (qty > 0)
);

alter table public.lt_runs     enable row level security;
alter table public.lt_screens  enable row level security;
alter table public.lt_theses   enable row level security;
alter table public.lt_orders   enable row level security;
alter table public.lt_holdings enable row level security;
