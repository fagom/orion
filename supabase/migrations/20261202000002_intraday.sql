-- Phase 1: intraday decisions, agent runs, paper positions, scan runs.

create table public.scan_runs (
  id           uuid primary key default gen_random_uuid(),
  mode         text not null default 'live',
  desk_key     text not null,
  bar_ts       timestamptz,
  started_at   timestamptz not null default now(),
  finished_at  timestamptz,
  symbols      integer not null default 0,
  candidates   integer not null default 0,
  error        text,
  constraint scan_runs_mode_chk check (mode in ('live', 'replay'))
);

create index scan_runs_started_idx on public.scan_runs (started_at desc);

create table public.decisions (
  id               uuid primary key default gen_random_uuid(),
  created_at       timestamptz not null default now(),
  mode             text not null default 'live',
  session_date     date not null,
  desk_key         text not null,
  scan_run_id      uuid references public.scan_runs (id) on delete set null,
  symbol           text not null,
  exchange         text not null,
  side             text not null,
  setup            text not null,
  bar_ts           timestamptz not null,
  score            numeric(6, 2) not null,
  score_parts      jsonb not null default '{}'::jsonb,
  features         jsonb not null default '{}'::jsonb,
  entry            numeric(18, 4) not null,
  stop             numeric(18, 4) not null,
  target           numeric(18, 4) not null,
  proposed_qty     integer not null,
  final_qty        integer,
  status           text not null default 'proposed',
  review           jsonb not null default '{}'::jsonb,
  gate             jsonb,
  config_versions  jsonb not null default '{}'::jsonb,
  position_id      uuid,
  constraint decisions_mode_chk check (mode in ('live', 'replay')),
  constraint decisions_side_chk check (side in ('BUY', 'SELL')),
  constraint decisions_status_chk check (
    status in ('proposed', 'reviewing', 'vetoed', 'blocked', 'filled', 'error', 'expired')
  )
);

-- One live candidate per desk/symbol/setup/side per session keeps scans idempotent.
create unique index decisions_live_dedupe_uq
  on public.decisions (desk_key, symbol, setup, side, session_date)
  where mode = 'live';
create index decisions_session_idx on public.decisions (session_date desc, created_at desc);
create index decisions_scan_run_idx on public.decisions (scan_run_id);

create table public.agent_runs (
  id                  uuid primary key default gen_random_uuid(),
  created_at          timestamptz not null default now(),
  decision_id         uuid references public.decisions (id) on delete cascade,
  agent_key           text not null,
  agent_version       integer not null,
  role                text not null,
  purpose             text not null,
  status              text not null default 'running',
  provider            text,
  model               text,
  finished_at         timestamptz,
  latency_ms          integer,
  input_tokens        integer not null default 0,
  output_tokens       integer not null default 0,
  cache_read_tokens   integer not null default 0,
  cache_write_tokens  integer not null default 0,
  cost_usd            numeric(12, 6) not null default 0,
  verdict             jsonb,
  error               text,
  constraint agent_runs_status_chk check (status in ('running', 'succeeded', 'failed', 'skipped')),
  constraint agent_runs_purpose_chk check (purpose in ('review', 'escalation', 'risk_note', 'journal', 'research'))
);

create index agent_runs_decision_idx on public.agent_runs (decision_id);
create index agent_runs_agent_idx on public.agent_runs (agent_key, created_at desc);
create index agent_runs_created_idx on public.agent_runs (created_at desc);

create table public.positions (
  id             uuid primary key default gen_random_uuid(),
  mode           text not null default 'live',
  book           text not null default 'intraday',
  desk_key       text not null,
  decision_id    uuid references public.decisions (id) on delete set null,
  symbol         text not null,
  exchange       text not null,
  side           text not null,
  qty            integer not null,
  entry_price    numeric(18, 4) not null,
  stop           numeric(18, 4) not null,
  target         numeric(18, 4) not null,
  opened_at      timestamptz not null,
  closed_at      timestamptz,
  exit_price     numeric(18, 4),
  exit_reason    text,
  gross_pnl      numeric(18, 4),
  charges        numeric(18, 4),
  net_pnl        numeric(18, 4),
  last_price     numeric(18, 4),
  last_price_at  timestamptz,
  constraint positions_mode_chk check (mode in ('live', 'replay')),
  constraint positions_book_chk check (book in ('intraday', 'longterm')),
  constraint positions_side_chk check (side in ('BUY', 'SELL')),
  constraint positions_qty_chk check (qty > 0),
  constraint positions_exit_reason_chk check (
    exit_reason is null or exit_reason in ('stop', 'target', 'square_off', 'manual', 'kill_switch')
  )
);

create index positions_open_idx on public.positions (mode, book) where closed_at is null;
create index positions_opened_idx on public.positions (opened_at desc);
create index positions_decision_idx on public.positions (decision_id);

alter table public.decisions
  add constraint decisions_position_fk foreign key (position_id) references public.positions (id) on delete set null;
create index decisions_position_idx on public.decisions (position_id);

alter table public.scan_runs  enable row level security;
alter table public.decisions  enable row level security;
alter table public.agent_runs enable row level security;
alter table public.positions  enable row level security;
